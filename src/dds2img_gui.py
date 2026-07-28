"""dds2img_gui: DDS 转图片的本地图形界面 (Tkinter)。

在原版基础上增加：
- 主窗口整体支持拖拽文件和文件夹
- 列表控件也支持直接拖入
- 输出目录支持拖入
- Windows 下依赖 tkinterdnd2，如不可用则自动降级为普通模式
- 右侧预览面板，选中文件即可预览并实时套用旋转/翻转
"""
from __future__ import annotations

import queue
import threading
from pathlib import Path
from tkinter import Tk, Label, StringVar, IntVar, BooleanVar, filedialog, messagebox, END, N, S, E, W
from tkinter import ttk, scrolledtext

from PIL import Image
from PIL import ImageTk
from PIL import UnidentifiedImageError

# 拖拽支持：可选依赖
try:
    from tkinterdnd2 import TkinterDnD, DND_FILES  # type: ignore
    _DND_OK = True
except Exception:  # pragma: no cover
    TkinterDnD = None  # type: ignore
    DND_FILES = None  # type: ignore
    _DND_OK = False

SUPPORTED_OUT = ("png", "jpg", "webp", "bmp", "tiff")
ROTATE_LABELS = ("0", "90", "180", "270")


def collect_files(paths: list[Path], recursive: bool) -> list[tuple[Path, Path]]:
    """把用户输入的文件/文件夹展开为 (dds_file, src_root) 二元组列表。"""
    out: list[tuple[Path, Path]] = []
    for p in paths:
        if not p.exists():
            continue
        if p.is_file():
            if p.suffix.lower() == ".dds":
                out.append((p, p.parent))
            continue
        if not p.is_dir():
            continue
        it = p.rglob("*.dds") if recursive else p.glob("*.dds")
        for f in it:
            if f.is_file():
                out.append((f, p))
    return out


def resolve_output(
    src_file: Path,
    src_root: Path,
    out_dir: Path | None,
    fmt: str,
    keep_tree: bool,
) -> Path:
    ext = fmt.lower()
    # 未指定输出目录时，输出到源文件所在目录（就地转换）
    if out_dir is None:
        return src_file.with_suffix(f".{ext}")
    if keep_tree:
        try:
            rel = src_file.relative_to(src_root)
            return (out_dir / rel).with_suffix(f".{ext}")
        except ValueError:
            pass
    return out_dir / f"{src_file.stem}.{ext}"


def apply_transform(im: Image.Image, rotate: int, flip_h: bool, flip_v: bool) -> Image.Image:
    if flip_h:
        im = im.transpose(Image.FLIP_LEFT_RIGHT)
    if flip_v:
        im = im.transpose(Image.FLIP_TOP_BOTTOM)
    # PIL 的 transpose 是逆时针方向命名，这里对应“顺时针 X°”
    if rotate == 90:
        im = im.transpose(Image.ROTATE_270)
    elif rotate == 180:
        im = im.transpose(Image.ROTATE_180)
    elif rotate == 270:
        im = im.transpose(Image.ROTATE_90)
    return im


def convert_one(
    src: Path,
    dst: Path,
    fmt: str,
    quality: int,
    rotate: int,
    flip_h: bool,
    flip_v: bool,
) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(src) as im:
        im.load()
        im = apply_transform(im, rotate, flip_h, flip_v)
        kw: dict = {}
        target = fmt.lower()
        if target in {"jpg", "jpeg"}:
            if im.mode in ("RGBA", "LA", "P"):
                im = im.convert("RGB")
            kw.update(quality=quality, optimize=True)
        elif target == "webp":
            kw["quality"] = quality
        elif target == "png":
            kw["optimize"] = True
        im.save(dst, **kw)


# ---------------------------------------------------------------------------
# GUI
# ---------------------------------------------------------------------------


def _parse_dnd_paths(data: str) -> list[Path]:
    """把 tkinterdnd2 传入的字符串解析成 Path 列表。

    tkinterdnd2 传的是 Tcl list 字符串，含空格路径会被 `{}` 包起来。
    """
    paths: list[Path] = []
    if not data:
        return paths
    buf = ""
    in_brace = False
    for ch in data:
        if ch == "{" and not in_brace:
            in_brace = True
            continue
        if ch == "}" and in_brace:
            in_brace = False
            if buf:
                paths.append(Path(buf))
                buf = ""
            continue
        if ch == " " and not in_brace:
            if buf:
                paths.append(Path(buf))
                buf = ""
            continue
        buf += ch
    if buf:
        paths.append(Path(buf))
    return paths


class App:
    def __init__(self) -> None:
        if _DND_OK:
            self.root = TkinterDnD.Tk()
        else:
            self.root = Tk()
        self.root.title("DDS 图片转换器")
        self.root.geometry("1180x700")
        self.root.minsize(980, 600)

        self.inputs: list[Path] = []
        self.msg_q: "queue.Queue[tuple[str, object]]" = queue.Queue()
        self.worker: threading.Thread | None = None
        self.cancel_flag = threading.Event()

        # 预览状态
        self._preview_src: Path | None = None   # 当前预览的源文件
        self._preview_im: Image.Image | None = None  # 已加载的原图 (未变换)
        self._preview_photo = None               # 防止 PhotoImage 被回收

        self._build_ui()
        self._register_dnd()
        self.root.after(80, self._drain_queue)

    # -- UI ------------------------------------------------------------------

    def _build_ui(self) -> None:
        self.root.columnconfigure(0, weight=3)
        self.root.columnconfigure(1, weight=2)
        self.root.rowconfigure(0, weight=1)

        left = ttk.Frame(self.root)
        left.grid(row=0, column=0, sticky=N + S + E + W)
        left.columnconfigure(0, weight=1)
        left.rowconfigure(2, weight=1)
        left.rowconfigure(4, weight=1)

        # 输入
        in_frame = ttk.LabelFrame(left, text="输入 (DDS 文件或包含 DDS 的文件夹, 支持拖拽)")
        in_frame.grid(row=0, column=0, sticky=N + S + E + W, padx=8, pady=6)
        in_frame.columnconfigure(0, weight=1)
        in_frame.rowconfigure(1, weight=1)

        btns = ttk.Frame(in_frame)
        btns.grid(row=0, column=0, columnspan=2, sticky=W, padx=6, pady=4)
        ttk.Button(btns, text="添加文件…", command=self._add_files).pack(side="left")
        ttk.Button(btns, text="添加文件夹…", command=self._add_folder).pack(side="left", padx=6)
        ttk.Button(btns, text="移除所选", command=self._remove_selected).pack(side="left")
        ttk.Button(btns, text="清空", command=self._clear).pack(side="left", padx=6)

        self.listbox = ttk.Treeview(in_frame, columns=("path",), show="headings", height=6)
        self.listbox.heading("path", text="路径 (可将文件或文件夹拖到此处)")
        self.listbox.column("path", anchor="w")
        self.listbox.grid(row=1, column=0, sticky=N + S + E + W, padx=(6, 0), pady=4)
        self.listbox.bind("<<TreeviewSelect>>", self._on_select_input)

        vsb = ttk.Scrollbar(in_frame, orient="vertical", command=self.listbox.yview)
        vsb.grid(row=1, column=1, sticky=N + S, pady=4)
        self.listbox.configure(yscrollcommand=vsb.set)

        # 选项
        opt = ttk.LabelFrame(left, text="选项")
        opt.grid(row=1, column=0, sticky=E + W, padx=8, pady=4)
        for c in (1, 3, 5):
            opt.columnconfigure(c, weight=1)

        ttk.Label(opt, text="输出格式").grid(row=0, column=0, sticky=W, padx=6, pady=4)
        self.fmt_var = StringVar(value="png")
        ttk.Combobox(
            opt,
            textvariable=self.fmt_var,
            values=SUPPORTED_OUT,
            state="readonly",
            width=8,
        ).grid(row=0, column=1, sticky=W, padx=6)

        ttk.Label(opt, text="质量 (JPG/WEBP)").grid(row=0, column=2, sticky=W, padx=6)
        self.quality_var = IntVar(value=95)
        ttk.Scale(
            opt,
            from_=1,
            to=100,
            orient="horizontal",
            variable=self.quality_var,
            command=lambda _v: self.quality_lbl.configure(text=str(int(self.quality_var.get()))),
        ).grid(row=0, column=3, sticky=E + W, padx=6)
        self.quality_lbl = ttk.Label(opt, text="95", width=4)
        self.quality_lbl.grid(row=0, column=4, sticky=W)

        ttk.Label(opt, text="旋转 (顺时针°)").grid(row=0, column=5, sticky=W, padx=6)
        self.rotate_var = StringVar(value="0")
        ttk.Combobox(
            opt,
            textvariable=self.rotate_var,
            values=ROTATE_LABELS,
            state="readonly",
            width=6,
        ).grid(row=0, column=6, sticky=W, padx=6)
        self.rotate_var.trace_add("write", lambda *_: self._update_preview())

        self.flip_h_var = BooleanVar(value=False)
        self.flip_v_var = BooleanVar(value=False)
        self.recursive_var = BooleanVar(value=True)
        self.keep_tree_var = BooleanVar(value=True)
        self.overwrite_var = BooleanVar(value=False)
        self.flip_h_var.trace_add("write", lambda *_: self._update_preview())
        self.flip_v_var.trace_add("write", lambda *_: self._update_preview())

        ttk.Checkbutton(opt, text="水平翻转", variable=self.flip_h_var).grid(row=1, column=0, sticky=W, padx=6, pady=4)
        ttk.Checkbutton(opt, text="垂直翻转", variable=self.flip_v_var).grid(row=1, column=1, sticky=W, padx=6, pady=4)
        ttk.Checkbutton(opt, text="递归搜索子目录", variable=self.recursive_var).grid(row=1, column=2, columnspan=2, sticky=W, padx=6, pady=4)
        ttk.Checkbutton(opt, text="保留相对目录结构", variable=self.keep_tree_var).grid(row=1, column=4, columnspan=2, sticky=W, padx=6, pady=4)
        ttk.Checkbutton(opt, text="覆盖已存在文件", variable=self.overwrite_var).grid(row=1, column=6, sticky=W, padx=6, pady=4)

        # 输出目录
        out_frame = ttk.LabelFrame(left, text="输出目录 (留空则输出到源文件所在目录, 可拖入文件夹)")
        out_frame.grid(row=3, column=0, sticky=E + W, padx=8, pady=4)
        out_frame.columnconfigure(0, weight=1)
        self.out_var = StringVar(value="")
        self.out_entry = ttk.Entry(out_frame, textvariable=self.out_var)
        self.out_entry.grid(row=0, column=0, sticky=E + W, padx=6, pady=6)
        ttk.Button(out_frame, text="选择…", command=self._pick_out).grid(row=0, column=1, padx=6, pady=6)

        # 进度 + 按钮
        run_frame = ttk.Frame(left)
        run_frame.grid(row=5, column=0, sticky=E + W, padx=8, pady=(0, 8))
        run_frame.columnconfigure(0, weight=1)
        self.progress = ttk.Progressbar(run_frame, mode="determinate")
        self.progress.grid(row=0, column=0, sticky=E + W, padx=(0, 8))
        self.run_btn = ttk.Button(run_frame, text="开始转换", command=self._start)
        self.run_btn.grid(row=0, column=1)
        self.cancel_btn = ttk.Button(run_frame, text="取消", command=self._cancel, state="disabled")
        self.cancel_btn.grid(row=0, column=2, padx=(6, 0))

        # 日志
        log_frame = ttk.LabelFrame(left, text="日志")
        log_frame.grid(row=4, column=0, sticky=N + S + E + W, padx=8, pady=4)
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)
        self.log = scrolledtext.ScrolledText(log_frame, height=10, wrap="none", state="disabled")
        self.log.grid(row=0, column=0, sticky=N + S + E + W, padx=6, pady=6)

        # 预览面板
        self._build_preview(self.root)

        try:
            style = ttk.Style()
            if "vista" in style.theme_names():
                style.theme_use("vista")
        except Exception:
            pass

    def _build_preview(self, parent) -> None:
        prev = ttk.LabelFrame(parent, text="预览 (选中列表中的文件, 实时套用旋转/翻转)")
        prev.grid(row=0, column=1, sticky=N + S + E + W, padx=(0, 8), pady=6)
        prev.columnconfigure(0, weight=1)
        prev.rowconfigure(0, weight=1)

        # 用 Label 承载图片，配深色背景便于看清透明/边缘
        self.preview_canvas = Label(
            prev, anchor="center", background="#2b2b2b",
            foreground="#dddddd", text="未选择文件",
        )
        self.preview_canvas.grid(row=0, column=0, sticky=N + S + E + W, padx=6, pady=6)
        self.preview_canvas.bind("<Configure>", self._on_preview_resize)

        self.preview_info = ttk.Label(prev, text="未选择文件", anchor="w")
        self.preview_info.grid(row=1, column=0, sticky=E + W, padx=6, pady=(0, 6))

    # -- 拖拽 ----------------------------------------------------------------

    def _register_dnd(self) -> None:
        if not _DND_OK:
            self._log("INFO", "未检测到 tkinterdnd2，拖拽功能不可用（仍可用按钮添加）。")
            return
        for widget in (self.root, self.listbox):
            widget.drop_target_register(DND_FILES)
            widget.dnd_bind("<<Drop>>", self._on_drop_inputs)
        self.out_entry.drop_target_register(DND_FILES)
        self.out_entry.dnd_bind("<<Drop>>", self._on_drop_out)

    def _on_drop_inputs(self, event) -> None:
        paths = _parse_dnd_paths(event.data)
        added = 0
        for p in paths:
            if p.exists():
                self.inputs.append(p)
                added += 1
        if added:
            self._log("INFO", f"已拖入 {added} 项")
            self._refresh_list()

    def _on_drop_out(self, event) -> None:
        paths = _parse_dnd_paths(event.data)
        for p in paths:
            if p.is_dir():
                self.out_var.set(str(p))
                return
        # 如果拖入的是文件，则取其父目录
        for p in paths:
            if p.exists():
                self.out_var.set(str(p.parent))
                return

    # -- 列表操作 ------------------------------------------------------------

    def _refresh_list(self) -> None:
        for iid in self.listbox.get_children():
            self.listbox.delete(iid)
        for p in self.inputs:
            self.listbox.insert("", END, values=(str(p),))

    def _add_files(self) -> None:
        files = filedialog.askopenfilenames(
            title="选择 DDS 文件",
            filetypes=(("DDS 文件", "*.dds"), ("所有文件", "*.*")),
        )
        for f in files:
            self.inputs.append(Path(f))
        self._refresh_list()

    def _add_folder(self) -> None:
        d = filedialog.askdirectory(title="选择包含 DDS 的文件夹")
        if d:
            self.inputs.append(Path(d))
            self._refresh_list()

    def _remove_selected(self) -> None:
        selected = self.listbox.selection()
        if not selected:
            return
        # 用值匹配，避免索引错位
        remove_values = {self.listbox.item(iid, "values")[0] for iid in selected}
        self.inputs = [p for p in self.inputs if str(p) not in remove_values]
        self._refresh_list()

    def _clear(self) -> None:
        self.inputs.clear()
        self._refresh_list()

    def _pick_out(self) -> None:
        d = filedialog.askdirectory(title="选择输出目录")
        if d:
            self.out_var.set(d)

    # -- 预览 ----------------------------------------------------------------

    def _first_dds_in(self, folder: Path) -> Path | None:
        try:
            for f in sorted(folder.rglob("*.dds")):
                if f.is_file():
                    return f
        except OSError:
            pass
        return None

    def _on_select_input(self, _event=None) -> None:
        sel = self.listbox.selection()
        if not sel:
            return
        value = self.listbox.item(sel[0], "values")[0]
        p = Path(value)
        target: Path | None = None
        if p.is_file() and p.suffix.lower() == ".dds":
            target = p
        elif p.is_dir():
            target = self._first_dds_in(p)
        if target is None:
            self._show_preview_message("该项中没有可预览的 .dds 文件")
            return
        self._load_preview(target)

    def _load_preview(self, src: Path) -> None:
        if self._preview_src == src and self._preview_im is not None:
            self._render_preview()
            return
        try:
            with Image.open(src) as im:
                im.load()
                self._preview_im = im.copy()
            self._preview_src = src
        except (OSError, UnidentifiedImageError) as e:
            self._preview_im = None
            self._preview_src = None
            self._show_preview_message(f"无法预览: {e}")
            return
        self._render_preview()

    def _update_preview(self) -> None:
        # 旋转/翻转变化时重绘（仅当已有图）
        if self._preview_im is not None:
            self._render_preview()

    def _on_preview_resize(self, _event=None) -> None:
        if self._preview_im is not None:
            self._render_preview()

    def _render_preview(self) -> None:
        if self._preview_im is None:
            return
        try:
            rotate = int(self.rotate_var.get() or "0")
        except ValueError:
            rotate = 0
        im = apply_transform(
            self._preview_im.copy(),
            rotate,
            self.flip_h_var.get(),
            self.flip_v_var.get(),
        )
        ow, oh = im.size

        # 适配当前预览区大小，等比缩放（不放大）
        avail_w = max(self.preview_canvas.winfo_width() - 12, 64)
        avail_h = max(self.preview_canvas.winfo_height() - 12, 64)
        scale = min(avail_w / ow, avail_h / oh, 1.0)
        disp = im
        if scale < 1.0:
            disp = im.resize((max(int(ow * scale), 1), max(int(oh * scale), 1)), Image.LANCZOS)

        if disp.mode not in ("RGB", "RGBA"):
            disp = disp.convert("RGBA")
        self._preview_photo = ImageTk.PhotoImage(disp)
        self.preview_canvas.configure(image=self._preview_photo, text="")
        assert self._preview_src is not None
        pct = int(scale * 100)
        self.preview_info.configure(
            text=f"{self._preview_src.name}  ·  {ow}×{oh}  ·  显示 {pct}%"
        )

    def _show_preview_message(self, msg: str) -> None:
        self._preview_photo = None
        self.preview_canvas.configure(image="", text=msg, foreground="#dddddd")
        self.preview_info.configure(text="")

    # -- 转换 ----------------------------------------------------------------

    def _log(self, level: str, msg: str) -> None:
        self.msg_q.put(("log", f"[{level}] {msg}"))

    def _drain_queue(self) -> None:
        try:
            while True:
                kind, payload = self.msg_q.get_nowait()
                if kind == "log":
                    self.log.configure(state="normal")
                    self.log.insert(END, str(payload) + "\n")
                    self.log.see(END)
                    self.log.configure(state="disabled")
                elif kind == "progress":
                    cur, total = payload  # type: ignore[misc]
                    self.progress.configure(maximum=total, value=cur)
                elif kind == "done":
                    self.run_btn.configure(state="normal")
                    self.cancel_btn.configure(state="disabled")
                    # 完成后不再弹窗，结果已在日志中体现
        except queue.Empty:
            pass
        self.root.after(80, self._drain_queue)

    def _start(self) -> None:
        if self.worker and self.worker.is_alive():
            return
        if not self.inputs:
            messagebox.showwarning("提示", "请先添加要转换的 DDS 文件或文件夹")
            return
        out_dir = self.out_var.get().strip()
        # 输出目录留空时，默认输出到每个源文件所在目录
        if out_dir:
            out_path: Path | None = Path(out_dir)
            try:
                out_path.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                messagebox.showerror("错误", f"无法创建输出目录: {e}")
                return
        else:
            out_path = None

        self.cancel_flag.clear()
        self.run_btn.configure(state="disabled")
        self.cancel_btn.configure(state="normal")
        self.log.configure(state="normal")
        self.log.delete("1.0", END)
        self.log.configure(state="disabled")

        args = dict(
            inputs=list(self.inputs),
            out=out_path,
            fmt=self.fmt_var.get(),
            quality=int(self.quality_var.get()),
            rotate=int(self.rotate_var.get() or "0"),
            flip_h=self.flip_h_var.get(),
            flip_v=self.flip_v_var.get(),
            recursive=self.recursive_var.get(),
            keep_tree=self.keep_tree_var.get(),
            overwrite=self.overwrite_var.get(),
        )
        self.worker = threading.Thread(target=self._run, kwargs=args, daemon=True)
        self.worker.start()

    def _cancel(self) -> None:
        self.cancel_flag.set()
        self._log("INFO", "已请求取消, 等待当前文件完成…")

    def _run(
        self,
        inputs: list[Path],
        out: Path | None,
        fmt: str,
        quality: int,
        rotate: int,
        flip_h: bool,
        flip_v: bool,
        recursive: bool,
        keep_tree: bool,
        overwrite: bool,
    ) -> None:
        files = collect_files(inputs, recursive)
        total = len(files)
        self.msg_q.put(("progress", (0, max(total, 1))))
        if not files:
            self._log("WARN", "未找到任何 .dds 文件")
            self.msg_q.put(("done", (0, 0, 0)))
            return

        transform_note: list[str] = []
        if rotate:
            transform_note.append(f"旋转 {rotate}°")
        if flip_h:
            transform_note.append("水平翻转")
        if flip_v:
            transform_note.append("垂直翻转")
        note = ("; 变换: " + ", ".join(transform_note)) if transform_note else ""
        dst_note = "输出到源文件所在目录" if out is None else f"输出到 {out}"
        self._log("INFO", f"共 {total} 个文件, {dst_note}, 开始转换{note}…")

        ok = fail = skip = 0
        for idx, (src, root) in enumerate(files, 1):
            if self.cancel_flag.is_set():
                self._log("INFO", "已取消。")
                break
            try:
                dst = resolve_output(src, root, out, fmt, keep_tree)
                if dst.exists() and not overwrite:
                    self._log("SKIP", f"{dst} 已存在")
                    skip += 1
                else:
                    convert_one(src, dst, fmt, quality, rotate, flip_h, flip_v)
                    self._log("OK", f"{src.name}  ->  {dst}")
                    ok += 1
            except Exception as e:
                self._log("FAIL", f"{src}: {e}")
                fail += 1
            self.msg_q.put(("progress", (idx, total)))

        self._log("INFO", f"完成: 成功 {ok}, 失败 {fail}, 跳过 {skip}")
        self.msg_q.put(("done", (ok, fail, skip)))


def main() -> None:
    app = App()
    app.root.mainloop()


if __name__ == "__main__":
    main()
