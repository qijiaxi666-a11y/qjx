# 上海市电力统调负荷与现货量价动态分析平台

基于 **FastAPI + SQLite + Chart.js** 构建的电力交易数据分析看板，支持 **96 点（15 分钟级）系统实际负荷、日前出清电价/开机台数、日内（实时）出清电价** 的增量自动同步、网页拖拽批量上传及多维度量价联动可视化。

## 核心功能
- **增量同步 & 网页上传**：自动扫描本地 `系统负荷数据`、`日前时段出清电量统计`、`日内时段出清电量统计` 三个目录，仅解析新增/修改文件；同时支持网页批量拖拽 `.xlsx` 自动识别类型入库。
- **量价联动看板**：每日负荷/电价双视图（支持滚轮缩放、单月聚焦、左右平移）、月度燃煤开机台数 vs 日前-日内价差（识别春检/秋检负价差）、多月 96 点曲线自由叠加、分月 P10-P90 波动带与日内电价剖析、任意日期 96 点实战对比、六大节假日退坡与价差自动测算。
- **公网写入保护**：设置环境变量 `ADMIN_TOKEN` 后，访客可自由浏览全部图表，仅持有管理员口令的用户可执行上传/同步操作，适合长期挂在公网作为个人作品集/简历项目展示。

## 本地运行
```powershell
# 1. 启动服务（自动增量同步上级目录的三个数据文件夹）
.\.venv\Scripts\uvicorn.exe app:app --host 0.0.0.0 --port 8000 --reload
```
打开浏览器访问：`http://127.0.0.1:8000`

## 公网免费部署指南（写入简历推荐）

> **注意**：`data/shanghai_power.db` 已预置本地同步好的 SQLite 数据库，上传至 GitHub 时请确认不涉及公司保密客户明细（本库仅含公开口径的上海市系统负荷及市场化时段出清统计）。

### 方式一：Render.com 一键免费部署（零运维，带 HTTPS 域名）
1. 将本 `shanghai_power_dashboard` 文件夹推送到你的 GitHub 仓库（含 `data/shanghai_power.db`、`render.yaml`、`requirements.txt`）。
2. 登录 [Render.com](https://render.com)，点击 **New → Blueprint**，选择该 GitHub 仓库。
3. 在环境变量里填入 `ADMIN_TOKEN`（自定义一个上传密码，防止陌生人篡改数据）。
4. 等待 2 分钟自动构建完成，即可获得永久 HTTPS 公网访问链接（如 `https://shanghai-power-analytics.onrender.com`），可直接写入简历！

### 方式二：国内云服务器（阿里云 / 腾讯云轻量服务器）Docker 部署
```bash
docker build -t shanghai-power-dashboard .
docker run -d -p 8000:8000 -e ADMIN_TOKEN=你的密码 -v $(pwd)/data:/app/data shanghai-power-dashboard
```
