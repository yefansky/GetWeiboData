# weboGet

Flask 页面内扫码登录微博并提取 Cookie 的小工具。

## 功能

- 页面直接显示微博扫码二维码（不打开新页面）
- 扫码成功后自动提取 Cookie
- Cookie 以单行 Header 格式写入 `weibo_cookie.txt`
- 页面实时显示 Cookie，并支持一键复制

## 本地运行

```bash
pip install -r requirements.txt
python weibo_cookie_qr_server.py
```

浏览器访问：`http://127.0.0.1:5000`

## Docker 运行

### 构建镜像

```bash
docker build -t weibo-cookie-app .
```

### 启动容器

```bash
docker run --rm -p 5000:5000 -v "$(pwd)/data:/app/data" weibo-cookie-app
```

建议在启动时指定工作目录，确保 cookie 文件落在挂载目录中：

```bash
docker run --rm -p 5000:5000 -v "$(pwd)/data:/app/data" -w /app/data weibo-cookie-app
```

这样扫码成功后会在宿主机 `./data/weibo_cookie.txt` 看到 Cookie 文件。
