# A7CR FL2/FL3 创意风格解锁工具（Windows）

在 **Sony ILCE-7CR（A7CR）固件 2.01** 上解锁原厂隐藏的 **FL2 / FL3 创意风格（Creative Look）**，并提供一套**可复现、逐字节校验、带备份与回退**的 Windows 操作工具链。

本仓库只包含**本次适配新增的 4 个执行脚本 + 操作说明**。固件逆向、原生 worker 构建等核心代码来自下列上游项目（MIT 许可），使用前需自行获取上游代码：

- [QAQLeonard/a7c2-tools](https://github.com/QAQLeonard/a7c2-tools) — A7C2 桌面工具，提供跨平台的 USB 服务模式通信（`transport.Session`、`pmca`）与原生 worker 源码（`installer.c` / `wbi.c`）
- [injectiver/a7cr-creative-look-tools](https://github.com/injectiver/a7cr-creative-look-tools) — A7CR 的 macOS 研究工具，提供离线候选推导链（`build_fl23_candidate.py`、`color_plan.py`、`build_native_workers.py`）与 A7CR 精确偏移
- [lzh2016zzz/a7cr-fl23-research](https://github.com/lzh2016zzz/a7cr-fl23-research) — A7CR FL2/FL3 研究笔记（偏移来源）
- [ma1co/OpenMemories](https://github.com/ma1co/OpenMemories) — PMCA 协议研究基础（间接）

---

## ⚠️ 严重警告（务必先读）

1. **这是非官方第三方修改**，会直接改写相机固件分区里的 `appFw.so` 和 `cpapp-b.bin` 文件。
2. **操作失败可能导致相机无法启动（变砖）**。虽然本工具包含逐字节校验和自动回滚，但**真实断电/超时场景没有任何人验证过**。
3. **完整实机回退/救砖能力未经验证**。本工具能恢复「原版文件 + 原版设置」，但**不能保证**在相机已无法进服务模式时还能救回。
4. 修改固件可能**违反索尼保修条款**。
5. **风险自负**。作者不对任何相机损坏负责。

**最低安全底线**：全程保持相机供电（电池 ≥50%，强烈建议接 AC 电源适配器），写入过程中**绝不拔线、绝不关机、绝不触碰相机**。

---

## 目录结构

```
a7cr-fl23-unlock/          ← 本仓库
├── README.md              ← 本说明
├── oneclick.py            ← 一键总控入口（逐步确认，串起整个流程）
├── tools/
│   ├── verify_service_readonly.py   ← 第①步：只读验证服务模式链路
│   ├── backup_readonly.py           ← 第②步：完整只读备份（8 文件）
│   ├── build_candidate_cp.py        ← 第②.5步：合并生成 candidate CP 单元
│   ├── preflight_readonly.py        ← 第③步：只读 worker 真机预检
│   └── install_fl23.py              ← 第④步：实际写入（不可逆）
└── docs/
    ├── SETUP.md           ← 环境准备（软件、材料、上游代码获取）
    └── WORKFLOW.md        ← 完整操作流程与经验总结

（还需自行准备，见 docs/SETUP.md）
a7c2-tools/                ← 上游 1（clone 得到，本脚本依赖其 src/fl23）
a7cr-creative-look-tools/  ← 上游 2（clone 得到，本脚本依赖其离线构建产物）
```

本仓库的 4 个脚本依赖上述两个上游目录**与本仓库并列**放置（`../a7c2-tools`、`../a7cr-creative-look-tools`）。

---

## 一句话原理

A7CR 在固件里其实**已经内置了 FL2/FL3 的完整处理代码**，只是默认被隐藏。解锁方式不是「重新签名整个固件」，而是：

1. 进入索尼**服务模式**（USB 身份从 `054C:0E86` 切到 `054C:0336`）
2. 通过 **JIRITSU 文件协议**上传一个**原生 worker（.so）**到相机
3. worker 在相机**运行中的 Linux 用户态**以 root 直接改写 `/usr/lib/appFw.so`（AP 程序）和 `/cp/cpapp-b.bin`（CP 程序）里的若干字节窗口
4. 通过 **Backup 协议**写入两个色彩单元（chroma + 矩阵）和 AP 绑定
5. 让 **WBI 保留镜像失效**（`image_drop → mode0`），强制相机重启后从修改后的文件重新加载

整个过程**不碰索尼的签名校验**（`is_sony_signed_update = False`），因为改的是「运行态文件」而非「重签名固件包」。

---

## 快速开始

### 方式一：一键总控（推荐）

完成 [docs/SETUP.md](docs/SETUP.md) 的准备后，直接运行：

```bash
python oneclick.py
```

它会逐步确认式地带你走完：环境自检 → 只读验证 → 备份 → 生成 candidate CP 单元 → worker 预检 → 写入。前三步零风险，写入前会两次确认。

### 方式二：手动分步

完整的分步操作见 [docs/SETUP.md](docs/SETUP.md)（准备）和 [docs/WORKFLOW.md](docs/WORKFLOW.md)（执行）。核心四步：

```bash
# ① 只读验证（确认工具链在你机身上可用）
python tools/verify_service_readonly.py --against cache-a7cr/<generation>

# ② 完整只读备份（产出 8 个文件 + 机身绑定）
python tools/backup_readonly.py --workspace backups/body-<serial> \
    --backup-copy backups/body-<serial>-copy

# ②.5 生成 candidate CP 单元（从备份 + A1 II 供体合并）
python tools/build_candidate_cp.py --backup backups/body-<serial>

# ③ 只读 worker 预检（确认 worker 能在相机以 root 执行）
python tools/preflight_readonly.py

# ④ 实际写入（不可逆，务必先读 WORKFLOW.md 的风险确认）
python tools/install_fl23.py --battery-percent <电量> --backup backups/body-<serial>
```

---

## 实测记录

本工具链于 2026-12-05 在一台 ILCE-7CR（固件 2.01）上完成端到端实测：只读备份 → 离线逆向 → worker 构建 → 真机写入 → 冷启动 → 重连核验，全链路通过。详细过程与经验见 [docs/WORKFLOW.md](docs/WORKFLOW.md)。

## 许可

本仓库的 4 个脚本与文档以 MIT 许可发布（见 LICENSE）。上游项目的代码版权归各自作者，使用前请遵守其 LICENSE 与 NOTICE。索尼固件、解密产物、色彩校准数据、worker 构建产物**不属于本仓库许可范围**，也不随本仓库分发（需用户按说明自行生成）。
