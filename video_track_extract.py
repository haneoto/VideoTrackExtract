#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
视频文件轨道提取工具 —— Qt 版（界面仿 Inviska MKV Extract）
依赖：pip install PySide6
      ffmpeg / ffprobe（放在本程序同目录，或加入系统 PATH）
"""
import json
import os
import shutil
import subprocess
import sys

from PySide6.QtCore import QSettings, Qt, QThread, Signal
from PySide6.QtGui import QAction, QFont, QIcon
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QFileDialog, QGridLayout, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
    QProgressBar, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

APP_TITLE = "视频文件轨道提取工具"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

TYPE_CN = {"video": "视频", "audio": "音频", "subtitle": "字幕"}
TYPE_EN = {"video": "video", "audio": "audio", "subtitle": "sub"}
TYPE_ORDER = {"video": 0, "audio": 1, "subtitle": 2}
CODEC_NAMES = {
    "h264": "AVC/H.264", "hevc": "HEVC/H.265", "av1": "AV1", "vp9": "VP9",
    "mpeg4": "MPEG-4 Part 2", "aac": "AAC", "ac3": "AC-3", "eac3": "E-AC-3",
    "mp3": "MP3", "opus": "Opus", "flac": "FLAC", "alac": "ALAC",
    "dts": "DTS", "truehd": "TrueHD", "av3a": "AV3A/AVS3-P3",
    "mov_text": "MOV_TEXT/tx3g",
    "subrip": "SubRip/SRT", "ass": "ASS", "webvtt": "WebVTT",
}
GENERIC_NAMES = {"videohandler", "soundhandler", "subtitlehandler", "sound handler",
                 "video handler", "subtitle handler", "core media video",
                 "core media audio", "iso media file produced by google, inc."}
VIDEO_EXTS = (".mp4", ".m4v", ".mov", ".mkv", ".m4a", ".3gp", ".ts", ".webm")


def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(sys.argv[0]))


def resource_path(name):
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, name)


def find_tool(name):
    exe = name + (".exe" if os.name == "nt" else "")
    for d in (app_dir(), getattr(sys, "_MEIPASS", None)):
        if d and os.path.isfile(os.path.join(d, exe)):
            return os.path.join(d, exe)
    return shutil.which(name)


FFMPEG = find_tool("ffmpeg")
FFPROBE = find_tool("ffprobe")


def fmt_channels(channels, layout):
    """把声道数/布局转成易读的中文，如 2.0、5.1"""
    layout = (layout or "").lower()
    base = layout.split("(")[0]
    names = {"mono": "单声道", "stereo": "2.0", "2.1": "2.1", "3.0": "3.0",
             "4.0": "4.0", "quad": "4.0", "5.0": "5.0", "5.1": "5.1",
             "6.1": "6.1", "7.1": "7.1", "5.1.4": "5.1.4", "7.1.4": "7.1.4",
             "9.1.6": "9.1.6", "22.2": "22.2"}
    if base in names:
        return names[base]
    by_count = {1: "单声道", 2: "2.0", 6: "5.1", 8: "7.1", 10: "5.1.4",
                12: "7.1.4", 16: "9.1.6"}
    if channels in by_count:
        return by_count[channels]
    return f"{channels} 声道" if channels else "未知"


def fmt_bitrate(bps):
    if not bps:
        return "未知"
    if bps >= 1_000_000:
        return f"{bps / 1_000_000:.2f} Mbps"
    return f"{bps / 1000:.0f} kbps"


def to_float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def probe(path):
    """读取文件中的 视频/音频/字幕 轨道（音频含码率）"""
    cmd = [FFPROBE, "-v", "error", "-show_streams", "-of", "json", path]
    r = subprocess.run(cmd, capture_output=True, creationflags=NO_WINDOW)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode("utf-8", "replace").strip() or "ffprobe 失败")
    info = json.loads(r.stdout.decode("utf-8", "replace"))
    streams = info.get("streams", [])
    tracks, counters = [], {}
    for s in streams:
        t = s.get("codec_type")
        if t not in TYPE_CN or s.get("disposition", {}).get("attached_pic"):
            continue
        counters[t] = counters.get(t, 0) + 1
        tags = {k.lower(): v for k, v in (s.get("tags") or {}).items()}
        name = tags.get("title") or tags.get("handler_name") or ""
        if name.strip().lower() in GENERIC_NAMES:
            name = ""
        codec = s.get("codec_name", "unknown")
        bitrate = to_float(s.get("bit_rate")) or to_float(tags.get("bps"))
        tracks.append({
            "index": s["index"], "type": t, "no": counters[t],
            "name": name or "未命名", "lang": tags.get("language", "und"),
            "codec": codec, "codec_text": CODEC_NAMES.get(codec, codec.upper()),
            "bitrate": bitrate,
            "channels": s.get("channels"), "layout": s.get("channel_layout"),
        })
    return tracks


def track_text(tr):
    text = (f"{TYPE_CN[tr['type']]} {tr['no']} - 名称：{tr['name']} | "
            f"语言：{tr['lang'].upper()} | 编码：{tr['codec_text']}")
    if tr["type"] == "audio":
        text += (f" | 声道：{fmt_channels(tr['channels'], tr['layout'])}"
                 f" | 码率：{fmt_bitrate(tr['bitrate'])}")
    return text


class ProbeWorker(QThread):
    """后台读取轨道信息（只读文件头，很快）"""
    loaded = Signal(str, object)    # 路径, 轨道列表
    failed = Signal(str, str)       # 路径, 错误信息

    def __init__(self, paths, parent=None):
        super().__init__(parent)
        self.paths = paths

    def run(self):
        for p in self.paths:
            if self.isInterruptionRequested():
                return
            try:
                tracks = probe(p)
            except Exception as e:  # noqa
                self.failed.emit(p, str(e))
                continue
            if not tracks:
                self.failed.emit(p, "没有可提取的轨道")
                continue
            self.loaded.emit(p, tracks)



def plan_output(track):
    """返回 (扩展名, ffmpeg 参数)"""
    t, c = track["type"], track["codec"]
    if t == "video":
        if c == "h264":
            return "h264", ["-c", "copy", "-f", "h264"]
        if c == "hevc":
            return "h265", ["-c", "copy", "-f", "hevc"]
        return "mkv", ["-c", "copy", "-f", "matroska"]
    if t == "audio":
        table = {"aac": ("aac", "adts"), "ac3": ("ac3", "ac3"), "eac3": ("eac3", "eac3"),
                 "mp3": ("mp3", "mp3"), "opus": ("opus", "ogg"), "flac": ("flac", "flac"),
                 "alac": ("m4a", "ipod"), "dts": ("dts", "dts"), "truehd": ("thd", "truehd"),
                 "av3a": ("av3a", "av3a")}
        ext, fmt = table.get(c, ("mka", "matroska"))
        return ext, ["-c", "copy", "-f", fmt]
    if c in ("mov_text", "tx3g"):
        return "srt", ["-c:s", "srt"]
    if c in ("subrip", "srt"):
        return "srt", ["-c", "copy"]
    if c == "ass":
        return "ass", ["-c", "copy"]
    if c == "webvtt":
        return "vtt", ["-c", "copy"]
    return "mks", ["-c", "copy", "-f", "matroska"]


class ExtractWorker(QThread):
    progress = Signal(int, int, str)     # 当前, 总数, 文件名
    done = Signal(int, list)             # 总数, 错误列表

    def __init__(self, tasks, opts, parent=None):
        super().__init__(parent)
        self.tasks, self.opts = tasks, opts

    def run(self):
        errors = []
        total = len(self.tasks)
        for i, (path, tr) in enumerate(self.tasks, 1):
            stem = os.path.splitext(os.path.basename(path))[0]
            base_dir = self.opts["out_dir"] or os.path.dirname(path)
            if self.opts["subdir"]:
                base_dir = os.path.join(base_dir, stem)
            ext, extra = plan_output(tr)
            out_name = f"{stem}.{TYPE_EN[tr['type']]}{tr['no']}.{tr['lang']}.{ext}"
            out_path = os.path.join(base_dir, out_name)
            self.progress.emit(i - 1, total, out_name)
            try:
                os.makedirs(base_dir, exist_ok=True)
                if os.path.exists(out_path) and not self.opts["overwrite"]:
                    errors.append(f"{out_name}：已存在，已跳过")
                    continue
                cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
                       "-i", path, "-map", f"0:{tr['index']}"] + extra + [out_path]
                r = subprocess.run(cmd, capture_output=True, creationflags=NO_WINDOW)
                if r.returncode != 0:
                    msg = r.stderr.decode("utf-8", "replace").strip().splitlines()
                    errors.append(f"{out_name}：{msg[-1] if msg else '提取失败'}")
            except OSError as e:
                errors.append(f"{out_name}：{e}")
        self.progress.emit(total, total, "")
        self.done.emit(total, errors)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_TITLE)
        self.resize(1100, 660)
        self.setAcceptDrops(True)
        self.worker = None
        self.probers = []
        self.pending = set()
        self.probe_errors = []
        self.settings = QSettings("VideoTrackExtract", "VideoTrackExtract")
        self._build_menu()
        self._build_ui()
        self._load_topmost()

    # ---------------- 界面 ----------------
    def _build_menu(self):
        mb = self.menuBar()
        m_file = mb.addMenu("文件(&F)")
        for text, slot in (("添加文件…", self.add_files_dialog),
                           ("添加文件夹…", self.add_folder_dialog),
                           ("清空列表", self.clear_list)):
            act = QAction(text, self)
            act.triggered.connect(slot)
            m_file.addAction(act)
        m_file.addSeparator()
        act_quit = QAction("退出", self)
        act_quit.triggered.connect(self.close)
        m_file.addAction(act_quit)

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        grid = QGridLayout(central)
        grid.setColumnStretch(0, 1)
        grid.setRowStretch(2, 1)

        grid.addWidget(QLabel("文件列表"), 1, 0)
        grid.addWidget(QLabel("批量提取"), 1, 1)

        # 左：文件 / 轨道树
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setFont(QFont("Microsoft YaHei UI", 11))
        self.tree.setStyleSheet("QTreeWidget::item { height: 28px; }")
        self.tree.setSelectionMode(QTreeWidget.SingleSelection)
        grid.addWidget(self.tree, 2, 0)

        # 右：批量面板
        right = QVBoxLayout()
        self.batch = QListWidget()
        self.batch.setFont(QFont("Microsoft YaHei UI", 11))
        self.batch.itemChanged.connect(self._on_batch_changed)
        right.addWidget(self.batch, 1)

        box = QGroupBox("选项")
        bl = QVBoxLayout(box)
        self.chk_overwrite = QCheckBox("覆盖已存在的文件")
        self.chk_overwrite.setChecked(True)
        self.chk_subdir = QCheckBox("每个文件输出到单独子文件夹")
        self.chk_top = QCheckBox("窗口置顶")
        for c in (self.chk_overwrite, self.chk_subdir, self.chk_top):
            bl.addWidget(c)
        right.addWidget(box)

        btn_add = QPushButton("添加文件…")
        btn_add.clicked.connect(self.add_files_dialog)
        btn_clear = QPushButton("清空列表")
        btn_clear.clicked.connect(self.clear_list)
        self.btn_begin = QPushButton("开始")
        self.btn_begin.clicked.connect(self.begin)
        for b in (btn_add, btn_clear, self.btn_begin):
            b.setMinimumHeight(32)
            right.addWidget(b)

        side = QWidget()
        side.setFixedWidth(270)
        side.setLayout(right)
        right.setContentsMargins(0, 0, 0, 0)
        grid.addWidget(side, 2, 1)

        # 顶部：除拖放外，也可直接粘贴文件/文件夹路径载入
        path_row = QHBoxLayout()
        path_row.addWidget(QLabel("文件/文件夹："))
        self.edit_path = QLineEdit()
        self.edit_path.setPlaceholderText("粘贴视频文件或文件夹的路径，按回车载入")
        self.edit_path.setClearButtonEnabled(True)
        self.edit_path.returnPressed.connect(self.add_from_path_edit)
        path_row.addWidget(self.edit_path, 1)
        btn_path = QPushButton("载入")
        btn_path.clicked.connect(self.add_from_path_edit)
        path_row.addWidget(btn_path)
        grid.addLayout(path_row, 0, 0, 1, 2)

        # 底部
        bottom = QHBoxLayout()
        bottom.addWidget(QLabel("输出目录："))
        self.edit_out = QLineEdit()
        self.edit_out.setPlaceholderText("留空则输出到源文件所在目录")
        bottom.addWidget(self.edit_out, 1)
        btn_browse = QPushButton("浏览…")
        btn_browse.clicked.connect(self.choose_out)
        bottom.addWidget(btn_browse)
        grid.addLayout(bottom, 3, 0, 1, 2)

        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(10)
        grid.addWidget(self.progress, 4, 0, 1, 2)

        self.status = QLabel("就绪（可拖入文件，或粘贴路径载入）")
        grid.addWidget(self.status, 5, 0, 1, 2)

    # ---------------- 拖放 ----------------
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = []
        for url in e.mimeData().urls():
            p = url.toLocalFile()
            if os.path.isdir(p):
                paths += [os.path.join(p, f) for f in sorted(os.listdir(p))
                          if f.lower().endswith(VIDEO_EXTS)]
            else:
                paths.append(p)
        self.add_files(paths)

    # ---------------- 窗口置顶 ----------------
    def _load_topmost(self):
        on = self.settings.value("always_on_top", False, type=bool)
        self.chk_top.setChecked(on)
        self.setWindowFlag(Qt.WindowStaysOnTopHint, on)   # 窗口尚未显示，直接设置
        self.chk_top.toggled.connect(self._toggle_topmost)

    def _toggle_topmost(self, on):
        self.settings.setValue("always_on_top", on)
        self.setWindowFlag(Qt.WindowStaysOnTopHint, on)
        self.show()                                        # 修改窗口标志会隐藏窗口，需重新显示
        self.raise_()
        self.activateWindow()

    # ---------------- 文件管理 ----------------
    def add_from_path_edit(self):
        text = self.edit_path.text().strip()
        if not text:
            return
        p = text.strip('"').strip("'").strip()      # 兼容“复制为路径”带的引号
        p = os.path.normpath(os.path.expandvars(os.path.expanduser(p)))
        if os.path.isdir(p):
            files = [os.path.join(p, f) for f in sorted(os.listdir(p))
                     if f.lower().endswith(VIDEO_EXTS)]
            if not files:
                QMessageBox.information(self, "提示", "该文件夹中没有找到视频文件。")
                return
        elif os.path.isfile(p):
            files = [p]
        else:
            QMessageBox.warning(self, "路径不存在", f"找不到：\n{p}")
            return
        self.add_files(files)
        self.edit_path.clear()

    def add_files_dialog(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "选择视频文件", "",
            "视频文件 (*.mp4 *.m4v *.mov *.mkv *.m4a *.3gp *.ts *.webm);;所有文件 (*.*)")
        self.add_files(paths)

    def add_folder_dialog(self):
        d = QFileDialog.getExistingDirectory(self, "选择文件夹")
        if d:
            self.add_files([os.path.join(d, f) for f in sorted(os.listdir(d))
                            if f.lower().endswith(VIDEO_EXTS)])

    def _existing_paths(self):
        return {self.tree.topLevelItem(i).data(0, Qt.UserRole)
                for i in range(self.tree.topLevelItemCount())}

    def add_files(self, paths):
        if not paths:
            return
        if not FFPROBE:
            self._warn_tools()
            return
        known = self._existing_paths() | self.pending
        new = []
        for p in paths:
            p = os.path.normpath(p)
            if p in known or not os.path.isfile(p):
                continue
            known.add(p)
            new.append(p)
        if not new:
            return
        self.pending.update(new)
        w = ProbeWorker(new, self)
        w.loaded.connect(self._on_file_loaded)
        w.failed.connect(self._on_probe_failed)
        w.finished.connect(lambda w=w: self._on_probe_finished(w))
        self.probers.append(w)
        self.status.setText(f"正在读取 {len(new)} 个文件…")
        w.start()

    def _on_file_loaded(self, path, tracks):
        if path not in self.pending:      # 期间已被清空
            return
        top = QTreeWidgetItem(self.tree, [os.path.basename(path)])
        top.setData(0, Qt.UserRole, path)
        top.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        for tr in tracks:
            child = QTreeWidgetItem(top, [track_text(tr)])
            child.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
            child.setCheckState(0, Qt.Unchecked)
            child.setData(0, Qt.UserRole, tr)
        top.setExpanded(True)
        self._refresh_batch()

    def _on_probe_failed(self, path, msg):
        self.probe_errors.append(f"{os.path.basename(path)}：{msg}")

    def _on_probe_finished(self, w):
        if w in self.probers:
            self.probers.remove(w)
        self.pending.difference_update(w.paths)
        w.deleteLater()
        if self.probers:
            return
        self.status.setText(f"已载入 {self.tree.topLevelItemCount()} 个文件")
        if self.probe_errors:
            QMessageBox.warning(self, "部分文件未能载入", "\n".join(self.probe_errors[:10]))
            self.probe_errors.clear()

    def clear_list(self):
        if self.worker and self.worker.isRunning():
            return
        self.tree.clear()
        self.pending.clear()
        self._refresh_batch()
        self.status.setText("列表已清空")

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Delete and not (self.worker and self.worker.isRunning()):
            item = self.tree.currentItem()
            if item:
                top = item.parent() or item
                self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(top))
                self._refresh_batch()
        else:
            super().keyPressEvent(e)

    def choose_out(self):
        d = QFileDialog.getExistingDirectory(self, "选择输出目录")
        if d:
            self.edit_out.setText(os.path.normpath(d))

    # ---------------- 批量勾选 ----------------
    def _refresh_batch(self):
        keys = set()
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            for j in range(top.childCount()):
                tr = top.child(j).data(0, Qt.UserRole)
                keys.add((tr["type"], tr["no"]))
        self.batch.blockSignals(True)
        self.batch.clear()
        for key in sorted(keys, key=lambda k: (TYPE_ORDER[k[0]], k[1])):
            it = QListWidgetItem(f"{TYPE_CN[key[0]]}轨道 {key[1]}")
            it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Unchecked)
            it.setData(Qt.UserRole, key)
            self.batch.addItem(it)
        self.batch.blockSignals(False)

    def _on_batch_changed(self, item):
        key = item.data(Qt.UserRole)
        state = item.checkState()
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            for j in range(top.childCount()):
                child = top.child(j)
                tr = child.data(0, Qt.UserRole)
                if (tr["type"], tr["no"]) == key:
                    child.setCheckState(0, state)

    # ---------------- 提取 ----------------
    def _warn_tools(self):
        QMessageBox.warning(
            self, "缺少 ffmpeg",
            "未找到 ffmpeg / ffprobe。\n请将 ffmpeg.exe 和 ffprobe.exe 放在本程序同目录，"
            "或将其加入系统 PATH 后重新启动。")

    def begin(self):
        if self.worker and self.worker.isRunning():
            return
        if not FFMPEG:
            self._warn_tools()
            return
        tasks = []
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            path = top.data(0, Qt.UserRole)
            for j in range(top.childCount()):
                child = top.child(j)
                if child.checkState(0) == Qt.Checked:
                    tasks.append((path, child.data(0, Qt.UserRole)))
        if not tasks:
            QMessageBox.information(self, "提示", "请先勾选要提取的轨道。")
            return
        opts = dict(overwrite=self.chk_overwrite.isChecked(),
                    subdir=self.chk_subdir.isChecked(),
                    out_dir=self.edit_out.text().strip())
        self.btn_begin.setEnabled(False)
        self.progress.setRange(0, len(tasks))
        self.progress.setValue(0)
        self.worker = ExtractWorker(tasks, opts, self)
        self.worker.progress.connect(self._on_progress)
        self.worker.done.connect(self._on_done)
        self.worker.start()

    def _on_progress(self, cur, total, name):
        self.progress.setValue(cur)
        if name:
            self.status.setText(f"正在提取 ({cur + 1}/{total})：{name}")

    def _on_done(self, total, errors):
        self.btn_begin.setEnabled(True)
        if errors:
            self.status.setText(f"完成，{len(errors)} 项出现问题")
            QMessageBox.warning(self, "完成（有问题）", "\n".join(errors[:15]))
        else:
            self.status.setText(f"全部完成，共提取 {total} 个轨道")
            QMessageBox.information(self, "完成", f"已成功提取 {total} 个轨道。")

    def closeEvent(self, e):
        for w in list(self.probers):
            w.requestInterruption()
            if not w.wait(1500):
                w.terminate()
                w.wait()
        if self.worker and self.worker.isRunning():
            self.worker.wait(2000)
        super().closeEvent(e)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 10))
    icon_path = resource_path("app.ico")
    if os.path.isfile(icon_path):
        app.setWindowIcon(QIcon(icon_path))
    win = MainWindow()
    win.show()
    if not FFMPEG or not FFPROBE:
        win._warn_tools()
    sys.exit(app.exec())
