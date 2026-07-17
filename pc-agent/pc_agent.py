import base64
import hashlib
import json
import os
import re
import socket
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
DEFAULT_CONFIG = {
    "apiBaseUrl": "",
    "agentSecret": "",
    "debugPort": 9223,
    "lowStockLimit": 30,
}
MOBILE_USER_AGENT = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 "
    "Mobile/15E148 Safari/604.1"
)
OUT_STOCK_WORDS = ["已售罄", "售罄", "无货", "缺货", "补货中", "已抢光", "卖光", "下架", "商品已下架", "不可购买"]
IN_STOCK_WORDS = ["立即购买", "马上抢", "加入购物车", "购买", "去抢购", "可购买", "有货"]
LOGIN_WORDS = ["登录", "验证码", "安全验证", "请验证", "扫码登录", "注册", "手机号登录"]


def load_config():
    if not CONFIG_PATH.exists():
        CONFIG_PATH.write_text(json.dumps(DEFAULT_CONFIG, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已生成配置文件：{CONFIG_PATH}")
        print("请先填写 apiBaseUrl 和 agentSecret 后重新运行。")
        sys.exit(0)
    cfg = DEFAULT_CONFIG.copy()
    cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
    if not cfg.get("apiBaseUrl") or "部署后" in cfg.get("apiBaseUrl", ""):
        print("请先在 config.json 里填写 CloudBase 云函数 API 地址。")
        sys.exit(1)
    return cfg


def api_call(cfg, action, payload=None):
    body = json.dumps({"action": action, **(payload or {})}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        cfg["apiBaseUrl"],
        data=body,
        headers={"Content-Type": "application/json", "X-Agent-Secret": cfg.get("agentSecret", "")},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    if not data.get("ok"):
        raise RuntimeError(data.get("error") or "云端接口返回失败")
    return data


def clean_text(text):
    text = str(text or "")
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n{2,}", "\n", text)
    return text.strip()


def extract_urls(text):
    urls = re.findall(r"https?://[^\s\"'<>，。]+", text or "")
    out = []
    for url in urls:
        url = url.rstrip(").,;，。；")
        if url not in out:
            out.append(url)
    return out


def start_url(target):
    urls = extract_urls(target)
    if urls:
        return urls[0]
    return f"https://www.douyin.com/search/{urllib.parse.quote(clean_text(target))}?type=user"


def browser_paths():
    candidates = [
        os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%LocalAppData%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
    ]
    return [p for p in candidates if p and Path(p).exists()]


def open_json(url, timeout=3):
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def debug_running(port):
    try:
        open_json(f"http://127.0.0.1:{port}/json/version", 1)
        return True
    except Exception:
        return False


def ensure_browser(cfg, url):
    port = int(cfg.get("debugPort") or 9223)
    if not debug_running(port):
        paths = browser_paths()
        if not paths:
            raise RuntimeError("没有找到 Edge 或 Chrome。")
        profile = ROOT / "chrome_profile"
        profile.mkdir(exist_ok=True)
        subprocess.Popen([
            paths[0],
            f"--remote-debugging-port={port}",
            f"--user-data-dir={profile}",
            f"--user-agent={MOBILE_USER_AGENT}",
            "--window-size=430,900",
            "--new-window",
            url,
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(40):
            if debug_running(port):
                break
            time.sleep(0.3)
    req = urllib.request.Request(f"http://127.0.0.1:{port}/json/new?{urllib.parse.quote(url, safe='')}", method="PUT")
    raw = urllib.request.urlopen(req, timeout=5).read()
    tab = json.loads(raw.decode("utf-8", errors="replace"))
    return tab["webSocketDebuggerUrl"]


class CDPClient:
    def __init__(self, ws_url):
        parsed = urllib.parse.urlparse(ws_url)
        self.host = parsed.hostname or "127.0.0.1"
        self.port = parsed.port or 80
        self.path = parsed.path + (("?" + parsed.query) if parsed.query else "")
        self.sock = socket.create_connection((self.host, self.port), timeout=10)
        self.next_id = 1
        self.handshake()

    def handshake(self):
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {self.path} HTTP/1.1\r\nHost: {self.host}:{self.port}\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode("ascii"))
        res = self.sock.recv(4096)
        if b" 101 " not in res:
            raise RuntimeError("无法连接 Chrome 页面。")

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass

    def send_text(self, text):
        payload = text.encode("utf-8")
        header = bytearray([0x81])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        mask = os.urandom(4)
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(header + masked)

    def recv_exact(self, n):
        data = b""
        while len(data) < n:
            chunk = self.sock.recv(n - len(data))
            if not chunk:
                raise RuntimeError("Chrome 连接断开。")
            data += chunk
        return data

    def recv_text(self):
        first = self.recv_exact(2)
        opcode = first[0] & 0x0F
        length = first[1] & 0x7F
        if length == 126:
            length = struct.unpack("!H", self.recv_exact(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", self.recv_exact(8))[0]
        if first[1] & 0x80:
            mask = self.recv_exact(4)
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(self.recv_exact(length)))
        else:
            payload = self.recv_exact(length)
        if opcode == 8:
            raise RuntimeError("Chrome 关闭连接。")
        if opcode not in (0, 1):
            return ""
        return payload.decode("utf-8", errors="replace")

    def call(self, method, params=None):
        cid = self.next_id
        self.next_id += 1
        self.send_text(json.dumps({"id": cid, "method": method, "params": params or {}}, ensure_ascii=False))
        while True:
            msg = self.recv_text()
            if not msg:
                continue
            data = json.loads(msg)
            if data.get("id") == cid:
                if "error" in data:
                    raise RuntimeError(data["error"].get("message", "Chrome 执行失败"))
                return data.get("result", {})

    def eval(self, expression):
        res = self.call("Runtime.evaluate", {"expression": expression, "returnByValue": True, "userGesture": True})
        return (res.get("result") or {}).get("value")


def set_mobile(cdp):
    cdp.call("Network.enable")
    cdp.call("Network.setUserAgentOverride", {"userAgent": MOBILE_USER_AGENT})
    cdp.call("Emulation.setDeviceMetricsOverride", {"width": 430, "height": 900, "deviceScaleFactor": 3, "mobile": True})


PAGE_JS = r"""
(() => ({
  url: location.href,
  title: (document.querySelector('meta[property="og:title"]')||{}).content || document.title || location.href,
  text: document.body ? document.body.innerText : '',
  anchors: Array.from(document.querySelectorAll('a[href]')).map(a => ({href:a.href||'', text:(a.innerText||a.title||a.getAttribute('aria-label')||'').trim()}))
}))()
"""


def product_like(url, text=""):
    v = (url + " " + text).lower()
    return any(k in v for k in ["product", "goods", "item", "sku", "shop", "mall", "橱窗", "商品", "¥", "￥"])


def find_price(text):
    for pat in [r"(?:¥|￥)\s*(\d+(?:\.\d{1,2})?)", r"(?:价格|售价|券后价|到手价)\s*[:：]?\s*(\d+(?:\.\d{1,2})?)"]:
        m = re.search(pat, text or "")
        if m:
            return "¥" + m.group(1)
    return ""


def detect_stock(text, low_limit):
    text = clean_text(text)
    if any(w in text for w in OUT_STOCK_WORDS):
        return "out_stock", 0, "公开页面显示售罄/无货/下架"
    for pat in [r"(?:仅剩|只剩|还剩|剩余|库存|可售|余量)\s*[:：]?\s*(\d{1,5})\s*(?:件|个|份|台|双|套)?", r"(\d{1,5})\s*(?:件|个|份|台|双|套)\s*(?:库存|可售|有货|在售|可拍)"]:
        m = re.search(pat, text)
        if m:
            qty = int(m.group(1))
            if qty <= 0:
                return "out_stock", 0, "公开页面显示库存为 0"
            if qty < low_limit:
                return "low_stock", qty, f"公开页面显示少于 {low_limit} 件"
            return "in_stock", qty, "公开页面显示有库存"
    if any(w in text for w in IN_STOCK_WORDS):
        return "in_stock", None, "公开页面显示可购买，但未显示具体库存"
    return "unknown", None, "公开页面没有显示明确库存状态"


def item_key(url, name):
    return hashlib.sha1((url + "|" + name).encode("utf-8")).hexdigest()


def item_from_page(page, low_limit):
    text = page.get("text") or ""
    name = clean_text(page.get("title") or page.get("url") or "未识别商品")[:160]
    status, qty, note = detect_stock(text, low_limit)
    return {"itemKey": item_key(page.get("url", ""), name), "url": page.get("url", ""), "name": name, "price": find_price(text), "stockStatus": status, "visibleStock": qty, "note": note}


def page_needs_login(page):
    text = (page.get("text") or "") + " " + (page.get("title") or "")
    return any(w in text for w in LOGIN_WORDS) and not any(w in text for w in ["立即购买", "商品", "橱窗"])


def scan_task(cfg, task):
    low_limit = int(cfg.get("lowStockLimit") or 30)
    ws = ensure_browser(cfg, start_url(task["target"]))
    cdp = CDPClient(ws)
    try:
        cdp.call("Runtime.enable")
        set_mobile(cdp)
        time.sleep(3)
        page = cdp.eval(PAGE_JS) or {}
        if page_needs_login(page):
            api_call(cfg, "updateTask", {"taskId": task["_id"], "status": "need_login", "statusText": "需要登录/验证码，请到电脑 Chrome 处理", "needUserAction": True})
            print("需要你在电脑 Chrome 里完成登录/验证码。完成后助手会自动继续。")
            for _ in range(180):
                time.sleep(2)
                page = cdp.eval(PAGE_JS) or {}
                if not page_needs_login(page):
                    api_call(cfg, "updateTask", {"taskId": task["_id"], "status": "running", "statusText": "已检测到登录完成，继续扫描", "needUserAction": False})
                    break
        for _ in range(5):
            cdp.eval("window.scrollTo(0, document.body ? document.body.scrollHeight : 0); true")
            time.sleep(0.8)
        page = cdp.eval(PAGE_JS) or {}
        links = []
        seen = set()
        for a in page.get("anchors") or []:
            href = a.get("href") or ""
            text = clean_text(a.get("text") or "")
            if href.startswith("http") and href not in seen and product_like(href, text):
                seen.add(href)
                links.append({"url": href, "name": text})
                if len(links) >= 60:
                    break
        items = []
        if not links:
            items.append(item_from_page(page, low_limit))
        else:
            for idx, link in enumerate(links, 1):
                print(f"扫描 {idx}/{len(links)}：{link['name'] or link['url']}")
                api_call(cfg, "updateTask", {"taskId": task["_id"], "status": "running", "statusText": f"正在扫描 {idx}/{len(links)}"})
                cdp.call("Page.navigate", {"url": link["url"]})
                time.sleep(2.5)
                set_mobile(cdp)
                p = cdp.eval(PAGE_JS) or {}
                item = item_from_page(p, low_limit)
                if link.get("name") and (not item.get("name") or item["name"].startswith("http")):
                    item["name"] = link["name"]
                items.append(item)
        api_call(cfg, "saveResult", {"taskId": task["_id"], "items": items, "message": "电脑助手扫描完成"})
        print(f"任务完成：{len(items)} 个商品")
    finally:
        cdp.close()


def main():
    cfg = load_config()
    print("电脑助手已启动。请保持这个窗口打开。")
    print("手机网页创建任务后，这里会自动处理。")
    while True:
        try:
            data = api_call(cfg, "claimTask", {"agentName": os.environ.get("COMPUTERNAME", "pc-agent")})
            task = data.get("task")
            if task:
                print(f"收到任务：{task.get('target')}")
                try:
                    scan_task(cfg, task)
                except Exception as exc:
                    print("任务失败：", exc)
                    api_call(cfg, "updateTask", {"taskId": task["_id"], "status": "error", "statusText": "扫描失败", "message": str(exc), "needUserAction": False})
            else:
                time.sleep(5)
        except KeyboardInterrupt:
            print("已退出。")
            break
        except Exception as exc:
            print("连接云端失败：", exc)
            time.sleep(8)


if __name__ == "__main__":
    main()
