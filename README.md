# GitHub 每日精选

每天自动抓取 GitHub 热门和新晋仓库，用 AI 生成**中文分类和介绍**，输出成网页和 Markdown 日报。

## 数据来源
- GitHub Trending 每日热榜
- GitHub 搜索：近 7 天新建且 star > 50、近 30 天新建且 star > 300、安全和 LLM 方向新项目
- 自动去重，已经收录过的不再重复推荐，只更新 star 数

## 本地运行
```bash
python3 picks.py          # 只用 Python 标准库，不需要 pip install
open docs/index.html      # 在浏览器里查看
```
本地没有 AI key 时按关键词规则分类，介绍保留英文原文。想本地也出中文：`AI_API_KEY=你的key python3 picks.py`

## 部署到 GitHub（全自动）
1. 在 GitHub 新建一个公开仓库，把本目录推上去
2. 在 [DeepSeek 开放平台](https://platform.deepseek.com) 充值并创建 API key
3. 仓库 Settings → Secrets and variables → Actions → New repository secret，名字填 `DEEPSEEK_API_KEY`，值填 key
4. 打开仓库的 **Actions** 页面，选「每日更新」→ **Run workflow**，先手动跑一次
4. 之后每天北京时间 8:00 自动运行
5. 想在手机上看：Settings → Pages → Source 选 `main` 分支的 `/docs` 目录，
   访问给你的网址，在 Safari 里点「添加到主屏幕」，用起来就像一个 App

## 可调参数（环境变量）
| 变量 | 默认值 | 说明 |
|---|---|---|
| `MAX_NEW_PER_DAY` | 40 | 每天最多新收录几个 |
| `AI_MODEL` | `deepseek-chat` | 模型名 |
| `AI_BASE_URL` | DeepSeek 接口 | 换成其他 OpenAI 兼容接口即可切换厂商 |

## 文件
- `picks.py`：抓取、打分、分类、输出
- `docs/index.html`：网页（分类列表 → 点进去看项目卡片）
- `docs/data.js`：网页数据（自动生成）
- `data/repos.json`：所有收录记录
- `reports/日期.md`：每日 Markdown 日报
