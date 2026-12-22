# A7CR 固件增强工具（Windows）— FL2/FL3 创意风格 + 自定义快门声音

在 **Sony ILCE-7CR（A7CR）固件 2.01** 上：

- **解锁 FL2 / FL3 创意风格（Creative Look）**
- **自定义电子快门声音**：把你喜欢的 MP3 换成相机快门音，带桌面 GUI

整套工具提供**可复现、逐字节校验、带备份与回退**的 Windows 操作链。

> **v2.0 新增**：自定义快门声音（桌面 GUI + 任意音频导入）。详见 [CHANGELOG.md](CHANGELOG.md) 与 [docs/SOUND.md](docs/SOUND.md)。

本仓库只包含**执行脚本、worker 源码与操作说明**。固件逆向、原生 worker 构建等核心代码来自下列上游项目（MIT 许可），使用前需自行获取上游代码：

- [QAQLeonard/a7c2-tools](https://github.com/QAQLeonard/a7c2-tools) — A7C2 桌面工具，提供跨平台 USB 服务模式通信（`transport`、`pmca`）与原生 worker 源码（`installer.c` / `wbi.c` / `sound_files.c`）
- [injectiver/a7cr-creative-look-tools](https://github.com/injectiver/a7cr-creative-look-tools) — A7CR 的 macOS 研究工具，提供离线候选推导链与 A7CR 精确偏移
- [lzh2016zzz/a7cr-fl23-research](https://github.com/lzh2016zzz/a7cr-fl23-research) — A7CR FL2/FL3 研究笔记（偏移来源）
- [ma1co/OpenMemories](https://github.com/ma1co/OpenMemories) — PMCA 协议研究基础（间接）
- [solomontsao/a7cr-fully-unlocked](https://github.com/solomontsao/a7cr-fully-unlocked) — A7CR 第三方固件「SD 六槽位创意外观」（v2.50 / v2.51 布局变体，带图形界面）。本仓库快门声的 24 个补丁窗口与其改动区间**零重叠**，故两者可叠加使用

---

## ⚠️ 严重警告（务必先读）

> 🛠 **先看这条：相机反复重启 / 进不了菜单时的自救**
>
> 如果写入后相机出现**反复重启**（开机 → 几秒黑屏 → 重启，来回循环），或卡在某个界面进不去菜单：
>
> 1. 把相机调到 **拍照模式**（不要停在回放 / 设置界面）
> 2. 模式拨盘 / 曝光档位设到 **AUTO 档**
> 3. 在这个状态下进入 **系统初始化（相机初始化）**，把设置复位
>
> **遇到反复重启，先试这一条**，再考虑其他救砖手段。

1. **这是非官方第三方修改**，会直接改写相机固件分区里的 `appFw.so`、`cpapp-b.bin`，并在 `/usr/share/avsystemsound/` 下写入音频文件。
2. **操作失败可能导致相机无法启动（变砖）**。虽然本工具包含逐字节校验和自动回滚，但**真实断电/超时场景没有任何人验证过**。
3. **完整实机回退/救砖能力未经验证**。本工具能恢复「原版文件 + 原版设置」，但**不能保证**在相机已无法进服务模式时还能救回。
4. 修改固件可能**违反索尼保修条款**。
5. **风险自负**。作者不对任何相机损坏负责。

**最低安全底线**：全程保持相机供电（电池 ≥50%，强烈建议接 AC 电源适配器），写入过程中**绝不拔线、绝不关机、绝不触碰相机**。

---

## 🔔 重要限制：快门声音**仅支持电子快门**

**自定义快门声音只对「电子快门（Silent / Electronic Shutter）」生效。**

- ✅ **电子快门声音**：可替换为你导入的任意音频
- ❌ **机械快门声音**：**不支持**自定义（机械快门的物理机件声 + 内置音效无法通过本工具替换）

原因：本工具的音频补丁写入的是相机声音注册表中的 **kind 3（电子快门）** 单元。机械快门使用另一组单元（kind 1/2/10–15），其声学链路与 64 字节静音尾段约束不同，未在本工具范围内实现。

> 因此请把相机快门类型设为**电子快门**，并确认菜单「音频信号 / Audio Signals」为**开启**，才能听到你自定义的声音。

---

## 目录结构

```
a7cr-fl23-unlock/                    ← 本仓库
├── README.md                        ← 本说明
├── CHANGELOG.md                     ← 版本更新记录（2.0）
├── LICENSE
├── oneclick.py                      ← FL2/FL3 一键总控（逐步确认）
├── sound_studio.py                  ← 快门声音桌面 GUI 入口
├── a7cr_sound/                      ← 快门声音 GUI + 音频转换模块
│   ├── audio.py                     ← MP3/任意音频 → 相机原生 filter0
│   ├── native_codec.py              ← filter0 编解码
│   └── gui.py                       ← PySide6 主窗口
├── tools/
│   ├── FL2/FL3 解锁（1.0 保留）
│   │   ├── verify_service_readonly.py
│   │   ├── backup_readonly.py
│   │   ├── build_candidate_cp.py
│   │   ├── preflight_readonly.py
│   │   └── install_fl23.py
│   └── 快门声音（2.0 新增）
│       ├── relocate_sound_windows.py   ← AP 19 窗口重定位（推导参考）
│       ├── relocate_sound_cp.py        ← CP 5 窗口重定位（Thumb）
│       ├── map_sound_helpers.py        ← helper 地址映射（推导参考）
│       ├── build_sound_files.py        ← 构建音频文件写入 worker
│       ├── build_sound_installer.py    ← 构建 24 窗口 installer worker
│       ├── install_sound.py            ← 快门声音完整安装（含 WBI 失效）
│       └── run_worker.py               ← 通用 worker 上传执行器
├── native/                          ← 原生 worker C 源码
│   ├── sound_files_worker.c         ← 写音频 + CSV（remount /usr）
│   ├── mounts_worker.c              ← 只读 dump /proc/mounts
│   └── scan_worker.c                ← 只读扫描声音注册表
├── data/                            ← 已推导的窗口数据（无需重新推导）
│   ├── sound-relocated-windows.json    ← AP 19 窗口
│   └── sound-relocated-cp-windows.json ← CP 5 窗口
└── docs/
    ├── SETUP.md                     ← 环境准备
    ├── WORKFLOW.md                  ← FL2/FL3 操作流程
    └── SOUND.md                     ← 快门声音完整指南（2.0）
```

本仓库脚本依赖上游目录**与本仓库并列**放置（`../a7c2-tools`、`../a7cr-creative-look-tools`）。

---

## 一句话原理

### FL2/FL3 创意风格

A7CR 固件里**已内置 FL2/FL3 的完整处理代码**，只是默认隐藏。解锁不是「重签名整个固件」，而是：

1. 进入索尼**服务模式**（USB 身份 `054C:0E86` → `054C:0336`，详见下文「USB 身份与服务模式」）
2. 通过 **JIRITSU 文件协议**上传**原生 worker（.so）**
3. worker 在相机**运行中的 Linux 用户态**以 root 改写 `/usr/lib/appFw.so` 和 `/cp/cpapp-b.bin` 里的若干字节窗口
4. 通过 **Backup 协议**写入色彩单元与 AP 绑定
5. 让 **WBI 保留镜像失效**，强制重启后从修改后的文件重新加载

### 自定义快门声音

相机启动时会读取 `/usr/share/avsystemsound/` 下的声音描述文件。本工具：

1. 把 MP3 转成相机原生 **filter0** 音频格式（每 32 字节块 = 1 控制字节 + 31 残差，≤51200 字节、64 字节对齐）
2. 写入 `custom-shutter.bin`（音频）+ `custom.txt`（描述 CSV，kind 3 = 电子快门）
3. 改 `appFw.so` 的 19 处代码窗口，让启动加载器改读 `custom.txt` 而非原厂 `beeplist.txt`
4. 改 `cpapp-b.bin` 的 5 处窗口，启用电子快门自定义音效开关
5. WBI 失效 + 冷启动生效

---

## USB 身份与服务模式（人 / AI 都先读这段）

A7CR 插上电脑后**会先后出现两个不同的 USB 身份**，搞混就一步都走不下去：

| 身份 | 何时出现 | Zadig 里显示为 | 用途 |
|---|---|---|---|
| **`054C:0E86`** | 相机开机、USB 连接模式选「海量存储(MSC)」后**插上就有** | `ILCE-7CR` | **第一阶段**：主机在它上面完成认证 |
| **`054C:0336`** | 主机在 0E86 上完成认证后，**相机自己切换过去**才出现 | `Sony USB Device` | **第二阶段**：真正的服务模式通道（上传 worker、改固件、读分区都走它）|

> ⚠️ **`054C:0E8A` 是 A7C2（ILCE-7CM2）的身份，不是 A7CR 的。**
> 本仓库 `tools/install_sound.py` 已按机型覆盖：
> `core.MODEL = "ILCE-7CR"; usbdev.PID_MSC = 0x0E86`。
> 照抄别处（尤其是 A7C2 工具链）的 0E8A，会得到「找不到相机」。

### 为什么要给两个身份都装驱动

服务模式是**两段式**握手，不是插上就能用：

1. 主机在 `0E86` 上跑完认证 → 相机切换到 `0336`
2. `0336` 才是能上传 worker 的通道

因此**两个身份都必须能被 libusb 打开**（WinUSB / libusbK / libusb-win32 任选其一）。

### 换完驱动后相机显示「请检查所连接的设备」是正常的

把 MSC 驱动换成 WinUSB / libusbK 之后，电脑不再把相机当 U 盘，相机就显示
「请检查所连接的设备」—— **这是正常现象，不是故障**，说明第 1 阶段已就绪。

### 怎么自查（Windows 一行命令）

```powershell
Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -match 'VID_054C&PID_(0E86|0336)' } |
  Select-Object InstanceId, Status
```

- 只看到 `PID_0E86` → 相机在 MSC 模式，尚未认证
- 同时看到 `PID_0336` → 已进入服务模式，可以上传 worker
- 一个都没有 → 相机没开机 / USB 模式不是「海量存储」/ 线只供电不传数据 / 驱动没装

### 给 AI 助手的硬性要求

1. **不要假设 PID**：用本仓库的 `tools/install_sound.py`（已按机型覆盖为 `0E86`）；
   不确定就先跑只读检测（`--check-only`）看当前状态，再决定动作。
2. **别用 `list_dir` 之类探测去猜相机在不在**：直接用工具链预检，USB 往返越少越稳。
3. **写入期间不要拔线、不要按机身按键**，电量 ≥ 50%。
4. **按现象定位**：

   | 现象 | 含义 | 处理 |
   |---|---|---|
   | 找不到 `054C:0E86` | 驱动没装 / 不是 MSC 模式 | Zadig 装 WinUSB；确认菜单选「海量存储」 |
   | 找不到 `054C:0336` | 认证没过 / 相机已退出服务模式 | 保持连接重跑认证；仍不行则重启相机 |
   | 相机显示「请检查所连接的设备」 | **正常** | 忽略，继续认证流程 |

---

## 快速开始

### FL2/FL3 创意风格

完成 [docs/SETUP.md](docs/SETUP.md) 准备后：

```bash
python oneclick.py
```

逐步确认式：环境自检 → 只读验证 → 备份 → 生成 candidate CP 单元 → worker 预检 → 写入。前三步零风险，写入前两次确认。

手动分步见 [docs/SETUP.md](docs/SETUP.md) 与 [docs/WORKFLOW.md](docs/WORKFLOW.md)。

### 自定义电子快门声音

**方式一：桌面 GUI（推荐）**

```bash
pip install PySide6 numpy scipy imageio-ffmpeg
python sound_studio.py
```

窗口四步：① 导入 MP3/音频 → ② 选片段（≤2 秒）+ 音量 → ③ 转换预览 + 试听 → ④ 写入相机。

**方式二：命令行**

```bash
# 1) 转换音频（生成 native .bin）
python -c "from a7cr_sound import audio; print(audio.convert('你的.mp3', 'out_work', duration=1.0, peak=0.4))"

# 2) 构建两个 worker（需 ../a7c2-tools 已 clone）
python tools/build_sound_files.py --native out_work/custom-native.bin --out build/sound_files.so
python tools/build_sound_installer.py --out build/sound_installer.so

# 3) 只读预检查（零写入）
python tools/install_sound.py --check-only

# 4) 实际写入（含音频 + 24 窗口 + WBI 失效）
python tools/install_sound.py --install --battery-percent 80 --native out_work/custom-native.bin
```

完整细节、写入顺序、踩坑与验证方法见 [docs/SOUND.md](docs/SOUND.md)。

### 离线 HTML 工具（可选，无需安装）

单文件、纯离线的网页工具 `a7cr6-lut-builder-v10.html`（Release 附件，双击即用）：

- **⑥ 制作快门声**：选音频 → 机身原生 filter0 编码 → `custom-shutter.bin` + `custom.txt` → 一键素材包
- **⑦ 替换声音**：相机已装补丁后的换声音流程、兼容性说明与参考来源
- ⑥ 内含**电脑配置表**（OS / Python 3.9+ / pip 依赖 / ziglang / Zadig 装 WinUSB / 项目目录 / 路径 / 耗时），首次安装补丁前照着配一次即可

其 filter0 编码器与本仓库 `a7cr_sound/native_codec.py` **逐字节一致**（已交叉验证），用它产出的音频可放心写入。

下载：<https://github.com/hexie12331/a7cr-fl23-unlock/releases/download/v2.1/a7cr6-lut-builder-v10.html>

---

## 实测记录

- **2026-12-05**：FL2/FL3 创意风格在 ILCE-7CR（固件 2.01）完成端到端实测，全链路通过。
- **2026-12-06**：**自定义电子快门声音**在同一台 A7CR 上首次验证成功——MP3 → native codec → 文件写入 → 24 窗口程序补丁 → WBI 失效 → 冷启动，电子快门声音被替换为自定义音频。见 [docs/SOUND.md](docs/SOUND.md)。

---

## 许可

本仓库的脚本、worker 源码与文档以 MIT 许可发布（见 LICENSE）。上游项目的代码版权归各自作者，使用前请遵守其 LICENSE 与 NOTICE。

索尼固件、解密产物、色彩校准数据、**用户音频**、worker 构建产物（.so）**不属于本仓库许可范围**，也不随本仓库分发（需用户按说明自行生成）。
