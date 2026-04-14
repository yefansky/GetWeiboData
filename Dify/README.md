# Dify 微博评论抓取节点

将 `weibo_comments.py` 的全部代码粘贴到 Dify 的 Python 代码节点中即可使用。

## 输入

| 变量 | 类型 | 说明 |
|------|------|------|
| url | string | 微博详情页 URL，如 `https://weibo.com/7572025559/QzQQxqYrh` |
| cookie | string | 微博登录 Cookie（Header 格式） |

## 输出

```python
{
    "result": "# 微博评论导出\n\n- URL: ...\n- 一级评论数: 67\n..."  # Markdown 字符串
}
```

## 在 Dify 中配置

1. 新建一个 **代码执行** 节点
2. 粘贴 `weibo_comments.py` 全部内容
3. 添加两个输入变量：`url`（string）、`cookie`（string）
4. 输出变量名设为 `result`

## 获取 Cookie

使用项目根目录 `docker/` 文件夹部署扫码登录服务获取 Cookie。
