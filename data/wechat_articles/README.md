# WeChat Article Feed Input

This folder is the local fallback input for `wechat_account_feed` sources.

Each line in a `.jsonl` file should be one article object. The adapter accepts either:

- `all.jsonl`: mixed accounts, filtered by `account_name`.
- `<provider>_<account>.jsonl`: account-specific export.
- `<account>.jsonl`: account-specific export.

Required fields:

```json
{"account_name":"晚点LatePost","title":"文章标题","url":"https://mp.weixin.qq.com/s?...","published_at":"2026-07-06T08:00:00Z"}
```

Optional fields:

```json
{"digest":"摘要","content_text":"正文文本","biz":"Mz...","author":"作者","source_url":"供应商详情页"}
```

Rules:

- `url` must be a real `https://mp.weixin.qq.com/s?...` article URL.
- Non-WeChat URLs are ignored.
- Articles with low authenticity score are ignored.
- Top media and industry-data accounts must mention the target company alias before being linked to that company.
