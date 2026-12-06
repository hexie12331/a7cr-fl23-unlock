"""A7CR 快门声音工作室 — PySide6 主窗口。

流程：导入音频 → 选片段/调音量 → 转换预览/试听 → 写入相机。
"""
from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets as W
from PySide6.QtCore import Qt, Signal

from . import audio, native_codec

APP_TITLE = "A7CR 快门声音工作室"
WARN = ("⚠️ 非官方第三方修改，写入可能变砖，风险自负。写入时保持供电、勿拔线、勿操作相机。"
        "请先备份（本工具会在写入前自动备份）。")


class WaveformWidget(W.QWidget):
    """简单波形显示。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.samples: list[int] = []
        self.setMinimumHeight(120)
        self.setStyleSheet("background:#111;border:1px solid #333;border-radius:6px;")

    def set_samples(self, samples: list[int]):
        self.samples = samples
        self.update()

    def paintEvent(self, ev):
        p = QtGui.QPainter(self)
        p.fillRect(self.rect(), QtGui.QColor("#111"))
        if not self.samples:
            p.setPen(QtGui.QColor("#555"))
            p.drawText(self.rect(), Qt.AlignCenter, "（尚未载入音频）")
            return
        w, h = self.width(), self.height()
        mid = h / 2
        n = len(self.samples)
        # 降采样到宽度像素
        step = max(1, n // w)
        p.setPen(QtGui.QPen(QtGui.QColor("#4fc3f7"), 1))
        for x in range(w):
            lo = x * step
            hi = min(n, lo + step)
            if lo >= n:
                break
            seg = self.samples[lo:hi]
            if not seg:
                continue
            mx, mn = max(seg), min(seg)
            y1 = mid - (mx / 32768) * mid
            y2 = mid - (mn / 32768) * mid
            p.drawLine(x, int(y1), x, int(y2))
        p.setPen(QtGui.QPen(QtGui.QColor("#333"), 1))
        p.drawLine(0, int(mid), w, int(mid))


class MainWindow(W.QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_TITLE)
        self.resize(760, 640)
        self.source: Path | None = None
        self.workdir: Path | None = None
        self.report: dict | None = None
        self.duration_total: float | None = None
        self._build_ui()

    # ---------- UI ----------
    def _build_ui(self):
        central = W.QWidget()
        self.setCentralWidget(central)
        root = W.QVBoxLayout(central)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(10)

        title = W.QLabel(APP_TITLE)
        f = title.font(); f.setPointSize(15); f.setBold(True); title.setFont(f)
        root.addWidget(title)

        warn = W.QLabel(WARN); warn.setWordWrap(True)
        warn.setStyleSheet("color:#b8860b;background:#2b2b1b;border:1px solid #5a4a1a;border-radius:6px;padding:8px;")
        root.addWidget(warn)

        # 1. 导入
        box1 = W.QGroupBox("① 导入音频")
        l1 = W.QHBoxLayout(box1)
        self.file_label = W.QLabel("未选择文件")
        self.file_label.setStyleSheet("color:#888;")
        btn_pick = W.QPushButton("选择 MP3/音频…")
        btn_pick.clicked.connect(self.pick_file)
        l1.addWidget(btn_pick, 0)
        l1.addWidget(self.file_label, 1)
        root.addWidget(box1)

        # 2. 片段与音量
        box2 = W.QGroupBox("② 选择片段与音量")
        g = W.QGridLayout(box2)
        self.dur_info = W.QLabel("—")
        g.addWidget(W.QLabel("源时长："), 0, 0)
        g.addWidget(self.dur_info, 0, 1, 1, 3)

        g.addWidget(W.QLabel("起点(秒)："), 1, 0)
        self.start_spin = W.QDoubleSpinBox()
        self.start_spin.setRange(0, 3600); self.start_spin.setSingleStep(0.05); self.start_spin.setDecimals(2)
        g.addWidget(self.start_spin, 1, 1)

        g.addWidget(W.QLabel("时长(秒)："), 1, 2)
        self.len_spin = W.QDoubleSpinBox()
        self.len_spin.setRange(0.1, 2.0); self.len_spin.setValue(1.0); self.len_spin.setSingleStep(0.05); self.len_spin.setDecimals(2)
        g.addWidget(self.len_spin, 1, 3)

        g.addWidget(W.QLabel("音量："), 2, 0)
        self.vol = W.QSlider(Qt.Horizontal)
        self.vol.setRange(-20, 6); self.vol.setValue(0)
        self.vol_label = W.QLabel("0 dB")
        self.vol.valueChanged.connect(lambda v: self.vol_label.setText(f"{v} dB"))
        g.addWidget(self.vol, 2, 1, 1, 2)
        g.addWidget(self.vol_label, 2, 3)

        btn_row = W.QHBoxLayout()
        self.btn_convert = W.QPushButton("转换并预览")
        self.btn_convert.clicked.connect(self.do_convert)
        self.btn_convert.setEnabled(False)
        self.btn_play = W.QPushButton("▶ 试听")
        self.btn_play.clicked.connect(self.play_preview)
        self.btn_play.setEnabled(False)
        btn_row.addWidget(self.btn_convert)
        btn_row.addWidget(self.btn_play)
        btn_row.addStretch(1)
        g.addLayout(btn_row, 3, 0, 1, 4)
        root.addWidget(box2)

        # 3. 波形
        box3 = W.QGroupBox("③ 预览波形")
        l3 = W.QVBoxLayout(box3)
        self.wave = WaveformWidget()
        l3.addWidget(self.wave)
        self.stats = W.QLabel("—"); self.stats.setStyleSheet("color:#888;")
        self.stats.setWordWrap(True)
        l3.addWidget(self.stats)
        root.addWidget(box3, 1)

        # 4. 写入
        box4 = W.QGroupBox("④ 写入相机")
        l4 = W.QHBoxLayout(box4)
        self.btn_install = W.QPushButton("写入到相机…")
        self.btn_install.setEnabled(False)
        self.btn_install.clicked.connect(self.do_install)
        self.status = W.QLabel("请先完成转换")
        self.status.setStyleSheet("color:#888;")
        l4.addWidget(self.btn_install, 0)
        l4.addWidget(self.status, 1)
        root.addWidget(box4)

    # ---------- 逻辑 ----------
    def pick_file(self):
        path, _ = W.QFileDialog.getOpenFileName(
            self, "选择音频文件", "",
            "音频 (*.mp3 *.wav *.m4a *.aac *.flac *.ogg *.opus *.wma *.aiff *.aif);;所有文件 (*)")
        if not path:
            return
        self.source = Path(path)
        self.file_label.setText(f"{self.source.name}  ({self.source.stat().st_size/1024:.0f} KB)")
        self.file_label.setStyleSheet("color:#ddd;")
        dur = audio.probe_duration(self.source)
        self.duration_total = dur
        if dur:
            self.dur_info.setText(f"{dur:.2f} 秒")
            self.start_spin.setRange(0, max(0.0, dur - 0.1))
            self.len_spin.setValue(min(1.0, max(0.1, dur)))
        else:
            self.dur_info.setText("未知（压缩文件需指定时长）")
        self.btn_convert.setEnabled(True)
        self.btn_install.setEnabled(False)
        self.wave.set_samples([])
        self.stats.setText("—")

    def do_convert(self):
        if not self.source:
            return
        self.btn_convert.setEnabled(False)
        self.status.setText("转换中…")
        W.QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            if self.workdir and Path(self.workdir).exists():
                shutil.rmtree(self.workdir, ignore_errors=True)
            self.workdir = Path(tempfile.mkdtemp(prefix="a7cr-snd-"))
            peak = min(0.5, 0.4 * (10 ** (self.vol.value() / 20)))
            rep = audio.convert(self.source, self.workdir,
                                start=self.start_spin.value(),
                                duration=self.len_spin.value(),
                                peak=peak)
            self.report = rep
            # 载入预览波形
            samples, _ = native_codec.read_wav(Path(rep["preview_wav"]))
            self.wave.set_samples(samples)
            self.stats.setText(
                f"编码 {rep['encoded_bytes']} 字节 · {rep['duration_seconds']} 秒 · "
                f"峰值 {rep['peak_fraction']:.2f} · 往返SNR {rep.get('software_roundtrip_snr_db')} dB · "
                f"削波 {rep['clipped_samples']}")
            self.btn_play.setEnabled(True)
            self.btn_install.setEnabled(True)
            self.status.setText("转换完成，可试听后写入相机")
            self.status.setStyleSheet("color:#4caf50;")
        except Exception as e:
            W.QMessageBox.critical(self, "转换失败", str(e))
            self.status.setText("转换失败")
        finally:
            W.QApplication.restoreOverrideCursor()
            self.btn_convert.setEnabled(True)

    def play_preview(self):
        if not self.report:
            return
        wav = Path(self.report["preview_wav"])
        if wav.exists():
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(wav)))

    def do_install(self):
        if not self.report:
            return
        native = Path(self.report["native_bin"])
        if not native.is_file():
            W.QMessageBox.critical(self, "错误", "找不到生成的 native 文件，请先转换。")
            return

        # 风险确认
        msg = (
            "即将把自定义快门声音写入相机，这会：\n\n"
            "• 改写相机 /usr 分区的音频文件与 custom.txt\n"
            "• 修改 appFw.so / cpapp-b.bin 的 24 处程序字节\n"
            "• 使 WBI 保留镜像失效（需冷启动生效）\n\n"
            "⚠️ 失败可能导致相机无法开机（变砖），风险自负。\n"
            "写入期间必须：保持供电、勿拔 USB、勿操作相机。\n\n"
            "建议先确认相机已开机、USB=MSC 模式、电池≥50%。\n\n"
            "是否继续？"
        )
        r = W.QMessageBox.warning(self, "写入确认", msg,
                                  W.QMessageBox.Yes | W.QMessageBox.No, W.QMessageBox.No)
        if r != W.QMessageBox.Yes:
            return

        # 电池百分比
        val, ok = W.QInputDialog.getInt(self, "电池电量", "请输入相机当前电量(%)（50-100）：", 80, 50, 100, 5)
        if not ok:
            return

        installer = Path(__file__).resolve().parent.parent / "tools" / "install_sound.py"
        if not installer.is_file():
            W.QMessageBox.critical(self, "错误", f"找不到安装脚本：\n{installer}")
            return

        self.btn_install.setEnabled(False)
        self.status.setText("写入中…（请勿操作相机、勿拔线）")
        self.status.setStyleSheet("color:#e6a23c;")
        W.QApplication.processEvents()

        try:
            import subprocess
            cmd = [sys.executable, str(installer), "--install",
                   "--battery-percent", str(val), "--native", str(native)]
            # 传入自动确认（脚本内还有一次 YES 提示，我们已用 GUI 确认过）
            proc = subprocess.run(cmd, input="YES\n", capture_output=True, text=True, timeout=600)
            out = (proc.stdout or "") + "\n" + (proc.stderr or "")
            if proc.returncode == 0:
                self.status.setText("写入完成，请冷启动")
                self.status.setStyleSheet("color:#4caf50;")
                W.QMessageBox.information(self, "写入完成",
                    "写入已完成。\n\n接下来：\n1. 拔 USB\n2. 正常关机\n3. 取电池等 ≥60 秒\n4. 装回开机\n\n"
                    "开机后重设 FL2/FL3，拍 FL2/FL3 验收快门声音。\n\n" + out[-800:])
            else:
                self.status.setText("写入失败，请检查输出")
                self.status.setStyleSheet("color:#f56c6c;")
                W.QMessageBox.critical(self, "写入失败", out[-1500:])
        except Exception as e:
            self.status.setText("写入出错")
            self.status.setStyleSheet("color:#f56c6c;")
            W.QMessageBox.critical(self, "写入出错", str(e))
        finally:
            self.btn_install.setEnabled(True)


def run():
    import sys
    app = W.QApplication(sys.argv)
    app.setStyle("Fusion")
    w = MainWindow()
    w.show()
    sys.exit(app.exec())
