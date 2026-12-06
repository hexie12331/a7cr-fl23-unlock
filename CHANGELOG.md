# 更新记录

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
