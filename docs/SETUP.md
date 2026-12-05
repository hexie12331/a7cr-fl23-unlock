# 环境准备（SETUP）

在开始任何操作前，请准备以下软件和材料。

---

## 一、需要准备的软件

| 软件 | 用途 | 获取方式 |
|---|---|---|
| Python 3.10+ | 运行脚本 | https://www.python.org/ |
| Git | 获取上游代码 | https://git-scm.com/ |
| Zadig | 给相机装 WinUSB/libusbK 驱动 | https://zadig.akeo.ie/ |
| Zig（经 pip 安装） | 交叉编译原生 worker | `pip install ziglang` |

### Python 依赖

```bash
pip install pyusb libusb-package pycryptodomex pyelftools unicorn ziglang
```

> 说明：`pyelftools` 的导入模块名是 `elftools`（不是 `pyelftools`），安装包名是 `pyelftools`。`unicorn` 用于离线模拟验证 worker；`ziglang` 用于 AArch64 交叉编译。

---

## 二、需要准备的材料

| 材料 | 用途 | 获取方式 |
|---|---|---|
| **A7CR 官方固件 2.01**（`BODYDATA.DAT`，约 1.14 GB） | 解出原版组件 + 计算 SHA-256 + 离线推导补丁 | 索尼官方支持页下载 |
| **ILCE-1M2（A1 II）官方固件 4.00**（`BODYDATA.DAT`） | 作为 FL2/FL3 色彩数据供体 | 索尼官方支持页下载 |
| 一台 **ILCE-7CR** 相机（固件 2.01） | 目标机身 | — |
| 一条**能传数据的 USB 线**（非纯充电线） | 连接相机 | — |
| 电源适配器（强烈建议） | 写入时保持供电 | — |

> **关键**：固件版本必须严格是 **2.01**。其他版本的原版 SHA-256 会不同，脚本会拒绝写入。

---

## 三、获取上游代码

本仓库的脚本依赖两个上游目录与本仓库**并列**放置。请按如下结构组织：

```bash
mkdir a7cr-work && cd a7cr-work
git clone https://github.com/QAQLeonard/a7c2-tools.git
git clone https://github.com/injectiver/a7cr-creative-look-tools.git
git clone <本仓库>
# 最终结构：
# a7cr-work/
#   ├── a7c2-tools/
#   ├── a7cr-creative-look-tools/
#   └── a7cr-fl23-unlock/   ← 本仓库
```

> 脚本用 `Path(__file__).parent.parent / "a7c2-tools"` 定位上游，因此三者必须并列。

---

## 四、生成离线产物（candidate 程序 + worker）

本仓库的脚本只是「执行器」，真正要写入的补丁产物（candidate 程序、worker `.so`）**不随本仓库分发**，需要你自己从官方固件生成。步骤：

### 4.1 解包官方固件，得到原版组件

参考 `a7cr-creative-look-tools` 的 `offline/inspect_sources.py` 和 `extract_components.py`（需要先把两个官方 `BODYDATA.DAT` 放到指定位置）。产出：

- `ILCE-7CR_2.01` 的 `appFw.so`（99,960,744 B）+ `cpapp-b.bin`（18,085,024 B）
- `ILCE-1M2_4.00` 的组件（供体）

### 4.2 离线推导补丁候选

```bash
cd a7cr-creative-look-tools
# 构建 FL23 候选（40+ 窗口补丁，unicorn 模拟验证）
python offline/build_fl23_candidate.py
# 合并色彩单元（生成 candidate 的 CP 单元）
python offline/color_plan.py
```

产物在 `private/offline/fl23-candidate/`（`appFw.so`、`cpapp-b.bin` 候选 + `audit.private.json`）。

### 4.3 构建原生 worker

```bash
cd a7cr-creative-look-tools
python offline/build_native_workers.py      # 5 个 worker .so
python offline/check_native_workers.py      # 20 个模拟用例验证
```

产物在 `private/native-workers/`（`workers.private.json` + 5 个 `.so`）。

> **注意**：`build_native_workers.py` 原本依赖一个私有的 `body-plan.private.json`（作者自己机身的文件，未随仓库分发）。你需要把它改成用你自己机身的绑定数据（见 WORKFLOW.md 第②步拿到的 `serial_sha256` 和 `ap_serial_sha256`），或直接改用本仓库的 `install_fl23.py`（它已改为从 `--backup` 读取绑定，不依赖该文件）。

---

## 五、装 USB 驱动（一次性）

相机有两个 USB 身份，**都要装 WinUSB 或 libusbK 驱动**：

| 身份 | VID:PID | 出现时机 |
|---|---|---|
| 海量存储（普通） | `054C:0E86` | 插上就有 |
| SonyUSBDevice（服务） | `054C:0336` | 认证成功后自动切换过去 |

用 Zadig（`Options → List All Devices`）分别给这两个身份装 **WinUSB** 或 **libusbK**。

> 装完 `0E86` 后，相机在资源管理器里**不再显示为磁盘**，这是正常的（正是我们要的——避免系统存储驱动干扰）。

---

## 六、检查依赖是否就绪

```bash
python -c "import usb, usb.core, libusb_package, Cryptodome, elftools, unicorn, ziglang; print('OK')"
```

输出 `OK` 即依赖就绪。然后继续 [WORKFLOW.md](WORKFLOW.md)。
