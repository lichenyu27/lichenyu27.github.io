# 营养午餐 · 成果展示

六年级《营养午餐》项目化学习 · 八小组作品展示站。

- 访问不带参数：进入「第 4 组两道新菜录音补传」页（专属上传口）
- 访问 `?group=4`：进入第 4 组经典展示页（逐道营养动画，`group4.html`）；其余小组使用简洁封面页
- 展示样式：其他小组为封面页显示小组名与今日菜单并播放介绍录音；第 4 组保留原经典播放器样式（8 幕逐道营养动画配分段录音）
- **作品上传已关闭**：其他小组不能在网页上传 / 修改 / 删除作品（后端 `/api/upload`、`/api/delete` 均返回 403）
- **第 4 组专属上传口**：仅开放「番茄木耳炒花菜」「山药排骨汤」两段分幕录音补传
  - `GET /api/g4_audio`：查看两段录音状态与时长
  - `POST /api/g4_audio`：表单字段 `slot=cauliflower|ribsoup`、`code`（第 4 组口令）、`audio`（MP3），一次传一段
  - 上传后自动转码 128k 单声道 MP3、替换 `audio/narration/<slot>.mp3`、重拼整段介绍 `audio/groups/4.mp3`，并更新 `data/groups/4.json`（记录 `narration` 更新时间与时长）、`index.json`，提交推送仓库
  - 非 MP3 可用[格式工厂网页版](https://z.pcgeshi.com/)转换
  - 经典页音频地址带 `?v=` 版本参数，替换后会立即读到新录音

## 目录

- `index.html`：单页应用（第 4 组录音补传页 + 各组简洁展示页，?group=4 跳转经典页）
- `group4.html`：第 4 组经典展示页（原版逐道营养动画播放器）
- `app.py`：Flask 后端（静态托管 + `/api/g4_audio` 录音补传；`/api/upload`、`/api/delete` 已关闭）
- `data/groups/`：各小组作品数据
- `audio/groups/`：各小组上传的单个介绍音频
- `audio/`、`audio/narration/`：第 4 组经典页的分幕录音（封面 + 7 段）
