# 飞牛录音 · VoiceVault for fnOS

把手机录音**留在自己的飞牛 NAS**，以原生 fnOS 应用的方式浏览、播放、搜索、整理，并支持可选的**本地语音转文字**。录音文件直接写在用户授权的 NAS 目录里，可在飞牛文件管理器中看见，数据不出设备。

本项目参考 [FN_RecordManager](https://github.com/zeng-qh/FN_RecordManager)（VoiceVault 录音保险箱）的录音管理理念与 ASR 边车协议，重新按 [飞牛应用开放平台](https://developer.fnnas.com/)规范实现为 **fnOS 原生应用（.fpk）**，通过统一网关与开放 API 完成目录授权、用户权限校验、语义化路径和宿主界面融合。

```
手机录音 / 网页上传 ──▶ ┌─────────────────────────────────────────────┐
  (同步到 NAS 目录)      │  VoiceVault（Python 3.12 标准库，Unix Socket）│
                        │  · 开放 API：授权目录 / ACL / 路径 / 平台配置   │
                        │  · 目录扫描 + SQLite 元数据 + 分片断点续传     │
                        │  · Range 播放 / 全文搜索 / 标题备注 / 导出      │
                        └──────────────┬──────────────────────────────┘
                                       │ 可选
                          ASR 边车（faster-whisper，复用 FN_RecordManager/asr）
```

## 开放 API 接入清单

全部能力均按官方文档声明在 `package/config/resource` 的 `api-scope` 中，且只声明实际使用的 5 项：

| 能力 | 入口 | Scope | 用途 |
| --- | --- | --- | --- |
| `pickSharedFile` / `authorizeSharedFile` | 前端 JS SDK | `trim.file.sharedAccess` | 管理员为应用授权固定录音目录 |
| `pickUserFile` / `authorizeUserFile` | 前端 JS SDK | `trim.file.userAccess` | 用户在应用内选择并授权个人目录 |
| `trim.file.getSharedAccessibleFolders` / `delSharedAccessibleFolder` | 后端 API | `trim.file.sharedAccess` | 查询/删除共享授权目录 |
| `trim.file.getUserAccessibleFolders` / `delUserAccessibleFolder` | 后端 API | `trim.file.userAccess` | 按当前用户 `uid` 查询/删除个人授权目录 |
| `trim.file.checkUserACL` | 后端 API | `trim.file.userAcl` | 返回文件列表、播放、修改、删除前校验 `readable/writable/deletable` |
| `trim.file.convertPath` | 后端 API | `trim.file.path` | 把 `/vol1/...` 转为「存储空间1/admin 的文件/…」展示 |
| `trim.system.getPlatformConfig` | 后端 API | `trim.system.getPlatformConfig` | 后端读取系统语言与版本 |
| `getPlatformConfig` / `setTitle` / `$on` / `openFile` / `showFileDetails` / `openFileManager` / `openAppSetting` / `openAppAuth` | 前端 JS SDK | 无 | 主题语言跟随、标题、宿主页面路由、独立浏览器路由授权与回调 |

实现要点：

- `manifest` 声明 `micro_app=true`（使用 JS SDK 必需）、`install_dep_apps=python312`、`os_min_version=1.2.0401`、`platform=all`。
- 入口走**统一网关** `/app/voicevault` → `${TRIM_APPDEST}/app.sock`；网关校验 NAS 登录态并转发 `X-Trim-Userid` / `X-Trim-Isadmin` / `X-Trim-Username`，服务端只信任这些 Header。
- 后端通过 Unix Socket `/var/run/trim_open_gateway_apiscope.socket` 调用 `POST /api/v1/trimapp`，`Authorization: Bearer $TRIM_API_TOKEN`；token 每次从进程环境变量读取，**不落盘、不返回前端**。
- 独立浏览器访问（`isStandaloneWeb=true`）时，授权走 `openAppAuth` 路由授权，`redirectUri=/app/voicevault/callback.html` 同域回调，校验 `state` 后以 `postMessage` 通知原页面刷新；同时提供「同步状态」按钮兜底。
- `$on('os/theme')` 与 `$on('os/language')` 仅在 `isWeb && !isStandaloneWeb` 的 Web 宿主中订阅。

## 目录结构

```text
FN_VoiceVault/
├── package/                  # fnOS 应用包源码（fnpack 打包目标）
│   ├── manifest              # 应用元数据、micro_app、运行时依赖
│   ├── ICON.PNG / ICON_256.PNG
│   ├── config/
│   │   ├── privilege         # run-as=package（专用应用用户）
│   │   └── resource          # api-scope + data-share(voicevault/recordings)
│   ├── app/
│   │   ├── ui/config         # 统一网关桌面入口
│   │   ├── server/
│   │   │   ├── server.py     # Unix Socket HTTP 服务、REST API、Range 播放、分片上传
│   │   │   ├── fnos_api.py   # 开放 API 客户端（Unix Socket + 错误码映射）
│   │   │   ├── store.py      # SQLite 元数据、授权目录扫描、上传会话
│   │   │   └── config.py     # 配置、设置持久化、路径安全校验
│   │   └── www/              # 原生 ES Module 前端（无构建步骤）
│   │       ├── index.html / callback.html / app.js / style.css
│   │       └── vendor/trim-app.js  # 本地打包的 @trimjs/web-app
│   ├── cmd/                  # main 及 8 个生命周期脚本
│   └── wizard/
├── client-cli/voicvault_sync.py   # 可选命令行增量上传器
├── scripts/run-local.sh           # 本地预览
├── scripts/build.sh               # fnpack 打包
├── tests/test_api.py              # 无需 fnOS 的端到端冒烟测试
└── .github/workflows/build-fpk.yml
```

## 安装与使用

### 1. 构建应用包

```bash
# 本地调试包（未签名，仅自用）
./scripts/build.sh
# 输出：dist/voicevault.fpk

# 正式上架：按 https://developer.fnnas.com/docs/quick-started/app-signing/ 导入开发者证书后
cd package && fnpack build
```

版本要求：**fnOS ≥ 1.2.0401，飞牛 App ≥ 1.34.0**（开放 API 一期能力的最低版本）。

### 2. 安装到 fnOS

将 `dist/voicevault.fpk` 传到 NAS，在「应用中心 → 安装本地包」安装。安装后从桌面打开「飞牛录音 VoiceVault」。

### 3. 授权录音目录

应用开箱自带一个应用共享目录（`voicevault/recordings`），可直接网页上传。要管理 NAS 上已有的录音：

1. 点击左侧 **＋ 授权我的目录**（普通用户可用）—— 选择手机录音同步目录，例如 `/vol1/1000/Recordings`、`/vol1/1000/MIUI/sound_recorder`；
2. 管理员可点击 **＋ 管理员共享授权** 为所有用户配置固定目录；
3. 授权后点「↻ 刷新」，应用会扫描目录中的音频并展示语义化路径；
4. 系统仍按当前登录用户的文件权限过滤：只有在 `trim.file.checkUserACL` 返回 `readable=true` 的文件才会出现在列表里，写入/删除分别检查 `writable` / `deletable`。

### 4. 录音管理

- **时间线**：按日期分组，搜索框同时命中文件名、标题、备注与文字稿全文；支持月份、来源分类筛选。
- **网页上传**：拖拽/多选音频，512KB 分片断点续传，失败指数退避重试；服务端按整文件 SHA-256 自动去重（⚡ 秒传）。
- **播放与详情**：Range 流式播放；左侧播放器 + 右侧文字稿；可编辑标题/备注/分类，导出 TXT / SRT；支持空格播放/暂停、←/→ 快退快进 5 秒。
- **宿主联动**：详情页可调用 `openFile`、`showFileDetails`、`openFileManager` 直接在飞牛系统中打开或定位文件。
- **主题与语言**：初始化读取 `getPlatformConfig`，Web 宿主内实时跟随系统明暗与语言切换。

### 5. 可选：本地语音转文字

转写边车可直接复用 [FN_RecordManager/asr](https://github.com/zeng-qh/FN_RecordManager/tree/main/asr)（faster-whisper + 可选 3D-Speaker 声纹分段）：

```bash
docker run -d --name voicvault-asr -p 8000:8000 --restart unless-stopped \
  -v voicvault-asr-models:/root/.cache \
  ghcr.io/zeng-qh/voicvault-asr:latest
```

然后在应用「⚙ 设置」中打开「启用语音转文字」，边车地址填 `http://<NAS-IP>:8000`，模型 2GB 设备选 `tiny`、4GB 推荐 `small`，可按需开启「上传后自动转写」与「说话人分段」。文字稿保存在 SQLite 中，文本不出 NAS。

### 6. 可选：命令行上传器

手机 Termux / 电脑可用 `client-cli/voicvault_sync.py` 增量同步（需携带已登录 fnOS 的 Cookie 以通过统一网关鉴权）：

```bash
python3 client-cli/voicvault_sync.py \
  --server https://nas.example.com --cookie 'sid=...' \
  --dir /sdcard/MIUI/sound_recorder --daemon --interval 900
```

## 本地开发与测试

无需 fnOS 设备即可运行后端与前端：

```bash
python3 tests/test_api.py    # 端到端冒烟测试（上传/去重/Range/编辑/统计/设置/删除）
./scripts/run-local.sh       # http://127.0.0.1:8080/app/voicevault/
```

本地模式无宿主时自动降级：平台配置使用系统环境默认值，目录权限检查在本地数据目录内放行，方便调试 UI 与接口。

## 服务端 API 一览

所有路径以 `/app/voicevault/api` 为前缀：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/health` | 运行状态、版本、开放 API 可用性 |
| GET | `/context` | 网关用户上下文 + 平台配置 |
| GET | `/access` | 已授权的共享/个人目录及语义化路径、可写标记 |
| POST | `/access/revoke` | 移除共享或个人目录授权 |
| GET | `/recordings` | 扫描授权目录并合并元数据（q / month / category / page / pageSize） |
| GET | `/recordings/{id}` | 详情（语义路径、ACL 权限） |
| PATCH | `/recordings/{id}` | 修改标题 / 备注 / 分类 / 时长（需 writable） |
| DELETE | `/recordings/{id}` | 删除录音文件与元数据（需 deletable） |
| GET | `/recordings/{id}/file` | 音频流（HTTP Range，需 readable） |
| GET | `/recordings/{id}/transcript` | 文字稿 |
| POST | `/recordings/{id}/transcribe` | 触发本地转写 |
| GET | `/recordings/{id}/transcript/export?format=txt\|srt` | 导出文字稿 |
| GET | `/stats` `/months` `/contacts` | 全库统计、月份与来源分类聚合 |
| POST | `/upload/init` | 分片上传初始化 / 续传探测 |
| PUT | `/upload/chunk/{uploadId}/{index}` | 上传单个分片（幂等） |
| POST | `/upload/complete/{uploadId}` | 顺序拼接 + 流式 SHA-256 + 入库去重 |
| GET / PUT | `/settings` | 转写、保留策略与每页条数设置（持久化到 settings.json） |

## 安全设计

- **最小权限**：`run-as=package`，专用用户 `voicevault`；不使用 root。
- **路径校验**：只接受 `/vol<N>/...` 卷路径（拒绝 `/volume-fake`、`%` 编码、`..` 穿越与符号链接越界），结合 `os.path.realpath` + `commonpath` 做完整目录边界判断。
- **用户权限边界**：授权只给应用用户 ACL，返回内容前始终按网关转发的 `X-Trim-Userid` 调用 `trim.file.checkUserACL`，不绕过当前用户的系统权限。
- **身份可信**：不信任客户端提交的用户 ID；token 仅从 `TRIM_API_TOKEN` 读取，不持久化、不暴露给前端。
- **ACL 故障保护**：权限检查整体失败时保留已有元数据并给出警告，不会误删录音记录。
- **文件识别**：使用规范化路径摘要作为记录 ID，不使用 inode，避免跨重启/文件系统误判。

## 已知限制

1. 授权选择器在独立浏览器中会打开系统授权页；移动端/平板浏览器若 `window.opener` 不可用，请回到应用点「同步状态」手动刷新。
2. 语音转文字为可选能力，默认关闭，需另行部署 ASR 边车；不开转写不影响备份、浏览和播放。
3. 本地调试包用 `--nosign` 生成，仅用于个人安装测试；上架开发者中心需完成应用签名。
4. 文件名自动来源分类（手机号 / 微信关键词）依赖录音命名规范，可在详情页手动修改并持久保存。

## 许可证

MIT
