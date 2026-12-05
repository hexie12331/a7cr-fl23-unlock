# 完整操作流程与经验总结（WORKFLOW）

按顺序执行。**任何一步未通过就停下排查，不要跳过。** 前三步（①②③）都是**只读、零风险**的，第④步才真正写入。

---

## 第①步：只读验证服务模式链路

**目的**：确认你的机身在 Windows 上能进服务模式、认证、只读回读程序，且回读字节与官方原版一致。

```bash
cd a7cr-fl23-unlock
python tools/verify_service_readonly.py --against cache-a7cr/<generation>
```

- `<generation>` 是你解包官方固件时的缓存目录（含原版 `appFw.so` / `cpapp-b.bin`）。
- 省略 `--against` 则用脚本内置的官方原版 SHA-256 比对。

**预期输出**：

```
appFw.so       99960744 B  sha256 6848096a…  [MATCH]
cpapp-b.bin    18085024 B  sha256 21606032…  [MATCH]
```

两个 `[MATCH]` = 通过。**这一步会触发相机切到 0336，第一次出现时需在 Zadig 里给 0336 装驱动**。

**经验**：
- 如果报「0336 未出现」但设备管理器里能看到一个 `Error` 状态的 `Sony USB Device (054C:0336)`，说明是**缺驱动**，装 WinUSB/libusbK 即可。
- A7CR 的 MSC 模式**不响应** SCSI 扩展命令 `0x7a`（`getCameraInfo` 会超时），所以机身识别必须走**纯 USB 描述符**（iProduct/iSerial），本脚本已如此实现。

---

## 第②步：完整只读备份

**目的**：产出你机身的完整备份（程序 + 设置快照 + 4 个 CP 单元），这是回退的唯一凭据，也是后续写入的机身绑定来源。

```bash
python tools/backup_readonly.py \
    --workspace backups/body-<你的序列号> \
    --backup-copy backups/body-<你的序列号>-copy
```

产出 8 个文件 + `backup.private.json`（含机身绑定 `serial_sha256` 和 `ap_serial_sha256`）。

**经验**：
- 备份是**只读**的，任何时候都能重做。建议写入前一定做一次。
- 双副本（workspace + backup-copy）会逐字节核验一致，防止单盘损坏。
- 记录下 `ap_serial_sha256`，后面构建 worker 和写入时要用。

---

## 第②.5步：生成 candidate CP 单元

**目的**：把真机备份的 CP 单元 + A1 II 供体合并，产出写入所需的 candidate 色彩单元（chroma + 矩阵）。

```bash
python tools/build_candidate_cp.py --backup backups/body-<你的序列号>
```

产出 `build/candidate-unit-02a40001.bin`（8192 B）和 `build/candidate-unit-02a4000d.bin`（28672 B）。

**经验**：这一步是纯离线、零相机写入的，用的是你第②步备份的真实单元（不是工厂默认），所以必须先做完备份。A7CR 的直接 READ40 单元读取会超时，所以单元是从备份快照里提取的，这也保证了「备份即来源」。

---

## 第③步：只读 worker 真机预检

**目的**：确认原生 worker 能在相机上以 root 执行（这是写入的前置能力验证，零固件写入）。

```bash
python tools/preflight_readonly.py
```

**预期输出**：

```
program_check 返回 240 B  status=0  phase=9  euid=0
wbi_check    返回 192 B  status=0  image_mode='2\n'
```

- `status=0` = 通过；`euid=0` = 以 root 运行；`phase=9` = 校验完成。
- `image_mode='2\n'` = WBI 处于 mode2，正是写入前需要的初始状态。

**经验**：这一步验证了「上传 worker → 相机执行 → 读回结果」整条链路。如果这里 `euid` 不是 0，后续写入一定失败。

---

## 第④步：实际写入（不可逆）

**⚠️ 执行前必须确认：**

1. 相机固件版本界面是 **2.01**
2. 电池 ≥50%（建议接 AC 电源）
3. 已完成第②步备份，并妥善保存
4. 已理解「变砖风险自负」的免责声明
5. 写入过程中**绝不碰相机、绝不拔线、绝不关机**

```bash
python tools/install_fl23.py \
    --battery-percent <电量百分比> \
    --backup backups/body-<你的序列号>
```

`--backup` 指向第②步生成的备份目录，脚本会从中读取机身绑定核对，避免误刷到别的相机。

**写入顺序**（脚本内部自动执行，每步读回校验）：

```
wbi_check(0)    只读校验 WBI 状态
cp_stage(1)     改写 /cp/cpapp-b.bin（CP 程序，52 个窗口）
   → 读回核对 CP = candidate
写 CP 单元 02a40001 / 02a4000d + SAVE3(02a4)
ap_stage(1)     改写 /usr/lib/appFw.so（AP 程序，6 个窗口）
   → 读回核对 AP = candidate
写 AP 绑定 02cf1287=0a / 02cf1289=0b + SAVE3(02cf)
wbi_stage(1)    使 WBI 保留镜像失效（image_drop → mode0）
```

**预期输出**：每一步 `✓`，最后打印「安装完成」。

---

## 第⑤步：冷启动（关键，不能省）

写入完成只是第一步。必须让相机完全断电重新加载：

1. **拔掉 USB 线**
2. **正常关机**（电源开关）
3. **等存取指示灯熄灭**
4. **取出电池，等待至少 60 秒**
5. **装回电池，开机**

> 为什么必须冷启动：worker 已经让 WBI 保留镜像失效，只有完全断电才能让相机从修改后的文件重新启动。跳过这步 = 修改不会生效。

---

## 第⑥步：重连核验 + 实拍验收

**重连核验**（确认修改已持久化、未被回滚）：

```bash
python tools/verify_service_readonly.py --against build/candidate-ref
```

预期读回：

```
appFw.so       4ff7051b…  [MATCH]   (= candidate)
cpapp-b.bin    7c6a4bac…  [MATCH]   (= candidate)
```

两个 `[MATCH]` = 修改已持久化。

**实拍验收**（最后一步，确认功能真的生效）：

1. 相机菜单重新选择/设置 **FL2、FL3**
2. 检查 **Fade（淡入淡出）= +1**
3. 分别拍 **FL2 / FL3 / ST** 各一张照片，回放确认色彩风格正常

---

## 回退（restore）

如果发现异常，你的原版备份在 `backups/body-<序列号>/`，可逆序回退：

```
ap_stage(2)   AP 程序从 candidate 还原到 original
cp_stage(2)   CP 程序从 candidate 还原到 original
写回原 CP 单元 + SAVE3(02a4)
写回原 AP 绑定(00) + SAVE3(02cf)
wbi_stage(1)  再次使 WBI 失效 + 冷启动
```

> 回退的前提是相机**仍能进服务模式**。若相机已无法开机/进服务模式，本工具无法救回。

---

## 经验总结（踩坑记录）

1. **架构区分**：`appFw.so` 是 AArch64，`cpapp-b.bin` 是 ARM/Thumb，反汇编和补丁必须按组件区分，不能统一处理。

2. **A7CR ≠ A7C2 换型号名**：同语义窗口的偏移位移量不统一，批量加 delta 会写错一半窗口。必须逐窗口核对原始字节（守卫校验）。

3. **色彩供体不同**：A7C2 用 ILCE-FX2 1.01，A7CR 用 ILCE-1M2（A1 II）4.00，数据不可互换。

4. **0x7a 扩展命令超时**：A7CR 的 MSC 模式不响应 SCSI 0x7a，机身识别必须用纯 USB 描述符，不能用 `getCameraInfo`。

5. **0336 缺驱动**：认证后相机切到 0336，但首次出现时是 `Error` 状态（缺驱动），libusb 枚举不到，会误报「未出现」。装 WinUSB/libusbK 即可。

6. **Windows 天然免「卸载磁盘」**：给 0E86 装 libusbK 后，相机不再被系统挂载为存储卷，等价于 macOS 的 `mac_usb.capture()`，无需额外处理。

7. **解包 O(n²) 卡死**：上游 fwtool 的 `ChunkedFile` 逐块拼接是 O(n²)，解 1.14GB 要 14 分钟。改为单遍 AES-CBC + `b''.join` 拼块，提速到 15 秒。

8. **zig 交叉编译**：`zig cc -target aarch64-linux-gnu -shared -fPIC ... -nostdlib` 可编译原生 worker，`-g0` 避免调试重定位。

9. **worker 是「运行态改文件」**：解锁不是重签名固件，而是服务模式 + JIRITSU 上传 worker 在相机 Linux 用户态以 root 直接改文件，再靠 WBI 失效让重启后重新加载——完全绕开索尼签名校验。

10. **冷启动不可省**：WBI 失效后必须完全断电重启，否则修改不生效。

---

## 免责声明

本工具仅供研究学习，作者不对任何相机损坏、数据丢失、保修失效负责。使用即表示你已理解并接受上述风险。
