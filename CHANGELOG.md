# 更新记录

## v2.1 (2026-12-20) — 离线 HTML 工具（v10）+ 上游项目清单更新

### 新增

- **Release 附件 `a7cr6-lut-builder-v10.html`**：单文件、纯离线网页工具，双击即用。
  - ①~⑤ 页签：A7CR 创意外观（a7look → A7CR6.BIN v7 生成、解析校验、图标实验室、内置自检、云端 LUT 库）
  - ⑥ 页签「制作快门声」：选音频 → 机身原生 filter0 编码 → `custom-shutter.bin` + `custom.txt` → 一键素材包
  - ⑦ 页签「替换声音」：相机已装补丁后的换声音流程、兼容性说明与参考来源
  - ⑥ 内新增**电脑配置表**：操作系统 / Python 3.9+ / `pip install -r requirements.txt` / ziglang /
    Zadig 给 `054C:0E86` 与 `054C:0336` 装 WinUSB / 项目目录 / 路径 / 磁盘 / 耗时 ——
    首次安装补丁前照着配一次即可，之后换声音复用同一套环境。
- 该 HTML 的 filter0 编码器与本仓库 `a7cr_sound/native_codec.py` **逐字节一致**（已交叉验证），
  用它产出的音频可放心写入相机。
- 下载：<https://github.com/hexie12331/a7cr-fl23-unlock/releases/download/v2.1/a7cr6-lut-builder-v10.html>

### 上游项目清单

- 新增 [solomontsao/a7cr-fully-unlocked](https://github.com/solomontsao/a7cr-fully-unlocked)：
  A7CR 第三方固件「SD 六槽位创意外观」（v2.50 / v2.51 布局变体，带图形界面）。
  它对 `appFw.so` 的改动区间与本仓库快门声的 24 个补丁窗口**零重叠**，故两者可叠加使用。

### 文档

- README 新增「**USB 身份与服务模式**」专章，写清 A7CR 的两个 USB 身份
  （`054C:0E86` 海量存储 → 认证后切 `054C:0336` 服务身份）、各自何时出现、
  为什么两个都要装驱动、为什么换完驱动相机显示「请检查所连接的设备」是正常现象、
  一行 PowerShell 自查命令，以及**给 AI 助手的硬性要求与现象对照表**。
- 特别标注：`054C:0E8A` 是 **A7C2** 的身份，不是 A7CR 的（A7CR 为 `0E86`），
  避免照抄别处工具链时得到「找不到相机」。
- README「**严重警告**」章节最前面新增**自救提示**：写入后相机**反复重启**
  （开机 → 几秒黑屏 → 重启）或进不了菜单时，先把相机调到**拍照模式 + AUTO 档**，
  再进入**系统初始化（相机初始化）**复位设置 —— 遇到反复重启先试这一条。

## v2.0 (2026-12-06) — 自定义电子快门声音

### 新增

- **桌面 GUI（`sound_studio.py`）**：PySide6 窗口，四步流程导入 → 选片段 → 预览试听 → 写入。
- **任意音频导入**：MP3 / WAV / M4A / AAC / FLAC / OGG / OPUS 等，经 ffmpeg 解码 + scipy 重采样，编码成相机原生 filter0 格式。
- **快门声音 24 窗口补丁**：从 A7C2 上游逐窗口重定位到 A7CR。
  - AP 侧 19 个代码窗口（声音读取器 + boot 钩子 + 路径 + shutdown），其中 13 条 PC 相对指令重编。
  - CP 侧 5 个窗口（机械/电子开关、选择器表、变体），4 条 Thumb 分支重编。
- **音频文件写入 worker**（`native/sound_files_worker.c`）：remount `/usr` 可写 → 写 `custom-shutter.bin` + `custom.txt` → 恢复只读，带回滚。
- **通用只读探测 worker**：`mounts_worker.c`（确认 `/usr` 挂载）、`scan_worker.c`（真机扫声音注册表）。
- **完整安装编排**（`tools/install_sound.py`）：installer 预检查 → 清理旧文件 → 写音频 → 写 24 窗口 → WBI 失效。

### 关键发现与验证

- **A7CR 声音注册表偏移与 A7C2 相同**（`base + 0x7ed2098`），kind 序列一致，真机只读探测确认。
- **快门声音补丁与 FL2/FL3 色彩补丁零冲突**（24 窗口与 40 窗口完全不重叠），可叠加安装。
- 动态 unicorn 模拟验证：补丁后读取器正确写入 kind 3（电子快门）描述符，其余 24 个描述符字节不变。
- 真机写入：`status=0 / writes=24 / rollback=0`，installer 内部逐窗口读回 + 全文件哈希校验通过。

### 限制

- **快门声音仅支持电子快门**（kind 3）。机械快门声音（kind 1/2/10–15）不在本工具范围。
- 音频时长 ≤2 秒，编码后 ≤51200 字节、64 字节对齐。
- 需在菜单开启「音频信号 / Audio Signals」才能听到。

---

## v1.0 (2026-12-05) — FL2/FL3 创意风格解锁

### 新增

- `oneclick.py` 一键总控（逐步确认）。
- 4 个可复现脚本：只读验证、完整备份、candidate CP 单元生成、worker 预检、实际写入。
- `docs/SETUP.md` 环境准备、`docs/WORKFLOW.md` 完整流程与经验。

### 验证

- ILCE-7CR 固件 2.01 端到端实测：只读备份 → 离线逆向 → worker 构建 → 真机写入 → 冷启动 → 重连核验。
