# Weibo Cookie Login

微博扫码登录获取 Cookie 的 Web 服务，Docker 一键部署。

## 功能

- 页面内显示微博扫码二维码
- 扫码成功后自动提取 Cookie 并保存到 `/app/data/weibo_cookie.txt`
- 页面实时显示 Cookie，支持一键复制

## 部署

```bash
cd docker
docker build -t weibo-cookie-login .
docker run --rm -p 5000:5000 -v "$(pwd)/data:/app/data" weibo-cookie-login
```

浏览器访问 `http://localhost:5000`，扫码登录后 Cookie 会保存到宿主机 `./data/weibo_cookie.txt`。

## API

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/` | Web 页面 |
| POST | `/api/qrcode/new` | 生成新二维码 |
| GET | `/api/qrcode/check` | 轮询扫码状态 |
| GET | `/api/status` | 获取当前状态 |
