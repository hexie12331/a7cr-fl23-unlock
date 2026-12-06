# 自定义电子快门声音 — 完整指南

> **前提：只能用电子快门。** 本工具把音频写入相机声音注册表的 **kind 3（电子快门）** 单元。机械快门（kind 1/2/10–15）的声学链路不同，不在范围内。

---

## 一、它做了什么

相机开机时会从 `/usr/share/avsystemsound/` 读取声音描述文件（原厂为 `beeplist.txt`）。本工具：

1. **音频转换**：MP3/任意音频 → ffmpeg 解码 44.1kHz 单声道 PCM → scipy 重采样 24kHz → 归一化 → **filter0 编码**
2. **文件写入**：`custom-shutter.bin`（音频，≤51200 B）+ `custom.txt`（CSV 描述，kind 3）
3. **程序补丁**：AP `appFw.so` 19 窗口（让启动加载器改读 `custom.txt`）+ CP `cpapp-b.bin` 5 窗口（电子快门音效开关）
4. **WBI 失效 + 冷启动**：强制重新从磁盘加载

### filter0 音频格式

- 每 **32 字节** 为一块：1 个控制字节 + 31 个有符号字节残差
- 控制字节低 4 位 = 2 的幂指数（scale = 1 << exponent）
- 编码后 ≤ **51200 字节**、**64 字节对齐**
- 24kHz 采样率下，51200 B ≈ 2 秒

---

## 二、准备工作（同 1.0）

1. Windows + Python 3.10+
2. 安装依赖：
   ```bash
   pip install pyusb libusb-package pycryptodomex pyelftools unicorn ziglang
   pip install PySide6 numpy scipy imageio-ffmpeg
   ```
3. 上游代码并列放置：
   ```
   <工作目录>/
   ├── a7cr-fl23-unlock/            ← 本仓库
   ├── a7c2-tools/                  ← git clone QAQLeonard/a7c2-tools
   └── a7cr-creative-look-tools/    ← git clone injectiver/a7cr-creative-look-tools
       └── private/native-workers/wbi-stage/wbi-stage.so   ← 需先生成
   ```
4. 相机：固件 **2.01**、USB 模式 = **影像传输(MSC)**、已安装 WinUSB/libusbK 驱动（`054C:0E86` + `054C:0336`）

---

## 三、使用（GUI）

```bash
python sound_studio.py
```

| 步骤 | 操作 | 说明 |
|---|---|---|
| ① 导入音频 | 点「选择 MP3/音频…」 | 支持 mp3/wav/m4a/aac/flac/ogg/opus 等 |
| ② 选片段 | 设「起点」和「时长」 | 时长 **≤2 秒**（相机硬限制）；音量可调 -20~+6 dB |
| ③ 转换预览 | 点「转换并预览」 | 显示波形 + 字节数/峰值/SNR/削波；点「▶ 试听」 |
| ④ 写入相机 | 点「写入到相机…」 | 风险确认 + 电量输入 → 自动执行完整安装 |

**调音建议**：削波(clipped) 最好为 0，若不为 0 就调低音量再转换；SNR > 40 dB 音质够用。

---

## 四、使用（命令行）

```bash
# 1) 转换音频
python -c "from a7cr_sound import audio; import json; print(json.dumps(audio.convert('你的.mp3','out_work',duration=1.0,peak=0.4),ensure_ascii=False,indent=2))"

# 2) 构建两个 worker（.so 产物不随仓库分发，需自己编译）
python tools/build_sound_files.py --native out_work/custom-native.bin --out build/sound_files.so
python tools/build_sound_installer.py --out build/sound_installer.so

# 3) 只读预检查（零写入，验证 24 窗口 before 全匹配）
python tools/install_sound.py --check-only

# 4) 实际写入
python tools/install_sound.py --install --battery-percent 80 --native out_work/custom-native.bin
```

### 安装器内部顺序（重要）

```
1. installer mode0     检查 24 窗口 before 是否匹配当前相机字节（不匹配则拒绝）
2. files mode2         清理可能残留的旧音频/CSV（幂等）
3. files mode1         写 custom-shutter.bin + custom.txt（remount /usr 可写）
4. installer mode1     写 24 窗口程序补丁（AP + CP）
5. wbi_stage mode1     使 WBI 保留镜像失效
```

**为什么先写文件再写程序**：boot 钩子一旦生效就会去读 `custom.txt`。必须先让文件存在，避免冷启动时读取失败。原厂设计也是「files before hook」。

---

## 五、写入后必须冷启动

1. 拔 USB
2. **正常关机**（菜单关机，别硬拔电池）
3. **取出电池，等 ≥60 秒**
4. 装回电池，开机

### 开机后检查

1. 菜单 → **「音频信号 / Audio Signals」** → 确认**开启**（关闭时快门不发声）
2. 快门类型设为**电子快门**
3. 拍一张，听声音

---

## 六、技术细节（给想深入的）

### 地址映射（A7C2 → A7CR）

| 代码区 | delta |
|---|---|
| 声音簇 `0x2759xxx~0x275axxx` | +0x300 |
| helper 大簇（`0x34d`/`0x368`/`0x36e`/`0x35a`） | +0x4e8 |
| libc 簇（`0x165`） | +0xe0 |
| allocator 簇（`0x305f`） | +0x458 |
| getter `0x2885488` → `0x288584c` | 显式 |
| CP helper `0x76fb02` → `0x76fd1a` | +0x218 |

helper 映射通过「对比同构 before 调用点」建立（零冲突），窗口数据见 `data/*.json`。

### 声音注册表

真机只读探测（`native/scan_worker.c`）确认：A7CR 的声音注册表在 **`appFw.so 基址 + 0x7ed2098`**，与 A7C2 相同，25 个 176 字节描述符，kind 序列：

```
slot:  0  1  2  3  4  5  6  7  8  9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24
kind:  1  2  3  8  7  9 17 18  4  5  6 16 19 20 21 22 23 24 25 10 11 12 13 14 15
```

**kind 3 在 slot 2 = 电子快门**。这是本工具唯一写入的单元。

### 与 FL2/FL3 补丁共存

两个补丁的窗口**完全不重叠**（AP 19 vs 40，CP 5 vs 7），可叠加安装。已实测叠加后相机正常工作。

---

## 七、回退

写入走 installer `mode=1`，回退走 `mode=2`（还原原字节）：

```bash
# 用 installer worker 的 mode=2 还原 24 窗口（需重新构建 installer 并用 mode2 请求）
# 或用备份的原始 appFw.so / cpapp-b.bin 恢复
```

文件侧：`tools/install_sound.py` 的 files worker 支持 `mode=2` 删除 `custom-shutter.bin` + `custom.txt`，相机即回退到原厂 `beeplist.txt` 声音。

**顺序**：先还原程序（boot 钩子），再删文件——否则钩子还在但文件没了。

---

## 八、常见问题

| 现象 | 排查 |
|---|---|
| 听不到自定义声音 | ① 菜单「音频信号」是否开启 ② 快门类型是否电子快门 ③ 是否完成冷启动（取电池≥60s） |
| 声音没变 | 确认写入 `status=0 / writes=24`；确认冷启动做了 |
| 转换时报「削波」 | 调低音量重新转换 |
| 转换报「所选片段几乎没有声音」 | 起点拖到有声音的位置 |
| 只读检查 status 非 0 | 用 `--check-only` 看具体错误码，通常是相机不匹配或已有其他补丁冲突 |
