# 抖音库存手机监控 - CloudBase 版本

GitHub 仓库：

```text
https://github.com/huaxie1112/douyin-shangpin
```

CloudBase 环境 ID：

```text
geren-d8ggn19r072fe7fba
```

这个版本用于：

- 手机访问云端网站
- 手机创建抖音扫描任务
- 你电脑上的“电脑助手”调用本机 Chrome 扫描抖音手机端页面
- 遇到登录、验证码时，手机网页提示你去电脑 Chrome 处理
- 扫描完成后，手机查看结果和历史变化

## 项目结构

```text
cloudbase-version/
  site/                 手机访问的网页
  functions/api/        CloudBase 云函数接口
  pc-agent/             电脑助手程序
  cloudbaserc.json      CloudBase 配置
  package.json          部署依赖
```

## 第一步：准备 CloudBase

`cloudbaserc.json` 已经配置为你的环境：

```text
geren-d8ggn19r072fe7fba
```

网页会发布到 `/douyin-stock/`，这样不会覆盖你之前上传的网站首页。

## 第二步：设置电脑助手密钥

建议设置一个只有你知道的密钥，例如：

```text
douyin-agent-你的随机字符串
```

部署云函数时，需要把这个密钥配置到云函数环境变量：

```text
AGENT_SECRET=你的密钥
```

电脑助手的 `pc-agent/config.json` 里也要填同一个密钥。

## 第三步：部署到 CloudBase

在 `cloudbase-version` 文件夹里运行：

```bash
npm install
npx tcb login
npx tcb framework deploy
```

部署完成后，需要拿到：

1. 静态网站访问地址：手机打开这个地址。
2. 云函数 HTTP 访问地址：填到手机网页“设置”里，也填到电脑助手 `config.json`。

如果你的 CloudBase 控制台没有自动创建云函数 HTTP 访问地址，请在控制台给 `api` 云函数开启 HTTP 访问。

## 第四步：配置电脑助手

进入：

```text
pc-agent/
```

复制一份配置文件：

```text
config.example.json -> config.json
```

然后填写：

```json
{
  "apiBaseUrl": "你的 CloudBase 云函数 HTTP 访问地址",
  "agentSecret": "你的电脑助手密钥",
  "debugPort": 9223,
  "lowStockLimit": 30
}
```

然后双击：

```text
pc-agent/启动电脑助手.bat
```

保持这个窗口打开。

## 第五步：手机使用

1. 手机打开 CloudBase 静态网站地址。
2. 点“设置”，填写云函数 HTTP 访问地址。
3. 输入抖音号、店铺名、商品名、商品链接或橱窗链接。
4. 点“开始扫描”。
5. 电脑助手会自动打开你电脑上的 Edge 或 Chrome。
6. 如果需要登录或验证码，手机网页会提示你去电脑 Chrome 处理。
7. 处理完成后，电脑助手会继续扫描。
8. 手机网页查看结果。

## 能查看什么

- 有库存
- 无库存 / 售罄
- 少于 30 件
- 未公开
- 新增商品
- 下架 / 本次未出现
- 价格变化
- 售罄状态变化

## 重要说明

- 手机网页不能直接控制你手机里的抖音 App。
- 云端也不能直接控制你电脑 Chrome。
- 所以必须保持电脑助手运行，由电脑助手主动连接云端任务。
- 程序不进入商家后台，不提交订单，不付款。
- 如果页面没有公开库存或数量选择器，会标记为“未公开”。

