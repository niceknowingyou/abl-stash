"""abl-stash: copy the drum sounds and one-shots used in an Ableton Live set to a folder.

Run:  python abl_stash.py [set.als ...]
Drag-and-drop needs `pip install tkinterdnd2`; without it, use the "Choose project" button.
"""

from __future__ import annotations

import gzip
import hashlib
import os
import re
import shutil
import sys
import threading
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

# ---------------------------------------------------------------- parsing

CAT_DRUM = "Drum Rack"
CAT_ONESHOT = "Simpler/Sampler"
CAT_CLIP = "Ljudklipp"
CAT_OTHER = "Övrigt"

INSTRUMENT_TAGS = {"OriginalSimpler", "MultiSampler", "DrumCell"}
TRACK_TAGS = {"MidiTrack", "AudioTrack", "GroupTrack", "ReturnTrack", "MainTrack", "MasterTrack"}


@dataclass
class Sample:
    name: str
    category: str
    track: str
    source: Path | None          # resolved file on disk, None if missing
    projects: set[str] = field(default_factory=set)


def load_set_xml(als: Path) -> ET.Element:
    data = als.read_bytes()
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    return ET.fromstring(data)


def _value(el: ET.Element | None, tag: str) -> str | None:
    if el is None:
        return None
    child = el.find(tag)
    return child.get("Value") if child is not None else None


def _track_name(track: ET.Element) -> str:
    name = track.find("Name")
    for tag in ("UserName", "EffectiveName"):
        v = _value(name, tag)
        if v:
            return v
    return track.tag


def _category(tags: list[str]) -> str | None:
    if "FreezeSequencer" in tags:
        return None                              # frozen-track renders, never wanted
    if "DrumGroupDevice" in tags:
        return CAT_DRUM
    if INSTRUMENT_TAGS.intersection(tags):
        return CAT_ONESHOT
    if "AudioClip" in tags:
        return CAT_CLIP
    return CAT_OTHER


def _ableton_dirs() -> list[Path]:
    """Folders where Live keeps the User Library and installed Packs."""
    home = Path.home()
    roots = [home / "Documents" / "Ableton", home / "Music" / "Ableton"]
    found = []
    for r in roots:
        for sub in ("User Library", "Factory Packs", "Packs"):
            if (r / sub).is_dir():
                found.append(r / sub)
    # Live's own config may point the library somewhere else
    prefs = Path(os.environ.get("APPDATA", home)) / "Ableton"
    for cfg in prefs.glob("Live */Preferences/Library.cfg"):
        try:
            text = cfg.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for m in re.finditer(r'<(?:ProjectPath|Path) Value="([^"]+)"', text):
            p = Path(m.group(1))
            for cand in (p, p / "User Library", p / "Factory Packs"):
                if cand.is_dir() and cand not in found:
                    found.append(cand)
    return found


def _project_root(als: Path) -> Path:
    """The folder holding "Ableton Project Info" (sets may sit in a subfolder)."""
    for d in [als.parent, *list(als.parents)[1:4]]:
        if (d / "Ableton Project Info").is_dir():
            return d
    return als.parent


class Resolver:
    """Turns a <FileRef> into a real path on this machine."""

    def __init__(self, als: Path):
        self.als = als
        self.project_dir = _project_root(als)
        # A set inside "Sets/" or a pack's subfolder: the project root may be higher up
        self.bases = [als.parent, *list(als.parents)[1:4]]
        self.lib_dirs = _ableton_dirs()
        self._index: dict[str, list[Path]] | None = None

    def resolve(self, fref: ET.Element) -> tuple[str, Path | None]:
        name, candidates = self._candidates(fref)
        for c in candidates:
            if c.is_file():
                return name, c
        size = _value(fref, "OriginalFileSize")
        hit = self._search_by_name(name, int(size) if size and size.isdigit() else None)
        return name, hit

    def _candidates(self, fref: ET.Element) -> tuple[str, list[Path]]:
        cands: list[Path] = []
        rel_parts: list[str] = []

        # Live 11/12
        path = _value(fref, "Path")
        if path:
            cands.append(Path(path))
        rel = _value(fref, "RelativePath")
        if rel:
            rel_parts = rel.replace("\\", "/").split("/")

        # Live 9/10
        rel_el = fref.find("RelativePath")
        if rel_el is not None and rel_el.get("Value") is None:
            rel_parts = [e.get("Dir", "") for e in rel_el.findall("RelativePathElement")]
        name = _value(fref, "Name")
        if name and (not rel_parts or rel_parts[-1] != name):
            rel_parts = [*rel_parts, name]
        data = fref.findtext("Data")
        if data:
            decoded = _decode_win_path(data)
            if decoded:
                cands.append(Path(decoded))

        rel_parts = [p for p in rel_parts if p]
        if not name:
            name = rel_parts[-1] if rel_parts else (Path(path).name if path else "?")

        if rel_parts:
            # ".." elements are relative to the project folder
            for base in self.bases:
                cands.append(base.joinpath(*[".." if p == ".." else p for p in rel_parts]))
            pack = _value(fref, "LivePackName")
            for lib in self.lib_dirs:
                if pack:
                    cands.append(lib / pack / Path(*rel_parts))
                cands.append(lib / Path(*rel_parts))
        return name, cands

    def _search_by_name(self, name: str, size: int | None) -> Path | None:
        if self._index is None:
            self._index = {}
            for dirpath, _dirs, files in os.walk(self.project_dir):
                for f in files:
                    self._index.setdefault(f.lower(), []).append(Path(dirpath) / f)
        hits = self._index.get(name.lower(), [])
        if size is not None:
            sized = [h for h in hits if h.stat().st_size == size]
            hits = sized or hits
        return hits[0] if hits else None


def _decode_win_path(hexdata: str) -> str | None:
    try:
        raw = bytes.fromhex("".join(hexdata.split()))
        text = raw.decode("utf-16-le").rstrip("\x00")
    except (ValueError, UnicodeDecodeError):
        return None
    return text if len(text) > 2 and text[1] == ":" else None


def scan_set(als: Path) -> list[Sample]:
    root = load_set_xml(als)
    resolver = Resolver(als)
    out: list[Sample] = []

    def walk(el: ET.Element, tags: list[str], track: str):
        if el.tag in TRACK_TAGS:
            track = _track_name(el)
        if el.tag == "SampleRef":
            fref = el.find("FileRef")
            cat = _category(tags)
            if fref is not None and cat:
                name, src = resolver.resolve(fref)
                out.append(Sample(name, cat, track, src, {als.name}))
            return                                   # skip SourceContext duplicates
        tags.append(el.tag)
        for child in el:
            walk(child, tags, track)
        tags.pop()

    walk(root, [], "")
    return out


def merge(samples: list[Sample]) -> list[Sample]:
    """One entry per file; the first (most specific) category wins."""
    order = {CAT_DRUM: 0, CAT_ONESHOT: 1, CAT_CLIP: 2, CAT_OTHER: 3}
    by_key: dict[str, Sample] = {}
    for s in sorted(samples, key=lambda s: order[s.category]):
        key = str(s.source).lower() if s.source else f"missing:{s.name.lower()}"
        if key in by_key:
            by_key[key].projects |= s.projects
        else:
            by_key[key] = s
    return sorted(by_key.values(), key=lambda s: (order[s.category], s.track.lower(), s.name.lower()))


# ---------------------------------------------------------------- copying

def _same_file(a: Path, b: Path) -> bool:
    if a.stat().st_size != b.stat().st_size:
        return False
    def h(p):
        return hashlib.md5(p.read_bytes()).digest()
    return h(a) == h(b)


def copy_samples(samples: list[Sample], dest: Path, by_category: bool) -> tuple[int, int, int]:
    copied = skipped = missing = 0
    for s in samples:
        if not s.source:
            missing += 1
            continue
        folder = dest / s.category.replace("/", "-") if by_category else dest
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / s.source.name
        n = 2
        while target.exists():
            if _same_file(s.source, target):
                break
            target = folder / f"{s.source.stem} ({n}){s.source.suffix}"
            n += 1
        if target.exists():
            skipped += 1
            continue
        shutil.copy2(s.source, target)
        copied += 1
    return copied, skipped, missing


# ---------------------------------------------------------------- GUI

def run_gui(initial: list[Path]):
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    try:
        from tkinterdnd2 import DND_FILES, TkinterDnD
        root = TkinterDnD.Tk()
        dnd = True
    except ImportError:
        root = tk.Tk()
        dnd = False

    root.title("abl-stash – samla trumljud från Ableton-projekt")
    root.geometry("900x600")

    projects: list[Path] = []
    all_samples: list[Sample] = []
    dest_var = tk.StringVar()
    cat_vars = {
        CAT_DRUM: tk.BooleanVar(value=True),
        CAT_ONESHOT: tk.BooleanVar(value=True),
        CAT_CLIP: tk.BooleanVar(value=False),
        CAT_OTHER: tk.BooleanVar(value=False),
    }
    subfolders_var = tk.BooleanVar(value=False)
    status_var = tk.StringVar()

    # --- top: projects
    top = ttk.Frame(root, padding=8)
    top.pack(fill="x")
    drop_text = "Dra in .als-filer här" if dnd else "Välj ett eller flera .als-projekt"
    drop = tk.Label(top, text=drop_text, relief="groove", bd=2, height=3, bg="#f4f4f4")
    drop.pack(side="left", fill="x", expand=True)
    ttk.Button(top, text="Välj projekt…", command=lambda: add_projects(
        filedialog.askopenfilenames(filetypes=[("Ableton Live Set", "*.als")]))).pack(side="left", padx=6)
    ttk.Button(top, text="Rensa", command=lambda: clear()).pack(side="left")

    # --- filters
    filt = ttk.Frame(root, padding=(8, 0))
    filt.pack(fill="x")
    ttk.Label(filt, text="Ta med:").pack(side="left")
    for cat, var in cat_vars.items():
        ttk.Checkbutton(filt, text=cat, variable=var, command=lambda: refresh()).pack(side="left", padx=4)

    # --- list
    cols = ("name", "cat", "track", "project", "path")
    tree = ttk.Treeview(root, columns=cols, show="headings")
    for c, label, w in zip(cols, ("Ljud", "Typ", "Spår", "Projekt", "Fil"), (200, 110, 130, 150, 300)):
        tree.heading(c, text=label)
        tree.column(c, width=w, anchor="w")
    tree.tag_configure("missing", foreground="#b00020")
    sb = ttk.Scrollbar(root, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=sb.set)
    tree.pack(side="left", fill="both", expand=True, padx=(8, 0), pady=6)
    sb.pack(side="left", fill="y", pady=6, padx=(0, 8))

    # --- bottom: destination + copy
    bottom = ttk.Frame(root, padding=8)
    bottom.pack(side="bottom", fill="x", before=tree)
    ttk.Label(bottom, text="Målmapp:").pack(side="left")
    ttk.Entry(bottom, textvariable=dest_var).pack(side="left", fill="x", expand=True, padx=4)
    ttk.Button(bottom, text="Bläddra…", command=lambda: dest_var.set(
        filedialog.askdirectory() or dest_var.get())).pack(side="left")
    ttk.Checkbutton(bottom, text="Undermappar per typ", variable=subfolders_var).pack(side="left", padx=6)
    copy_btn = ttk.Button(bottom, text="Kopiera", command=lambda: do_copy())
    copy_btn.pack(side="left")
    ttk.Label(root, textvariable=status_var, padding=(8, 0)).pack(side="bottom", fill="x", before=bottom)

    def selected() -> list[Sample]:
        return [s for s in all_samples if cat_vars[s.category].get()]

    def refresh():
        tree.delete(*tree.get_children())
        sel = selected()
        for s in sel:
            tree.insert("", "end", values=(
                s.name, s.category, s.track, ", ".join(sorted(s.projects)),
                str(s.source) if s.source else "SAKNAS – hittades inte på disken",
            ), tags=("missing",) if not s.source else ())
        miss = sum(1 for s in sel if not s.source)
        status_var.set(f"{len(projects)} projekt · {len(sel)} ljud valda"
                       + (f" · {miss} saknas" if miss else ""))

    def add_projects(paths):
        new = [Path(p) for p in paths if str(p).lower().endswith(".als")]
        new = [p for p in new if p not in projects]
        if not new:
            return
        status_var.set("Läser projekt…")

        def work():
            found, errors = [], []
            for p in new:
                try:
                    found.extend(scan_set(p))
                except Exception as e:                      # noqa: BLE001 - show to user
                    errors.append(f"{p.name}: {e}")
            root.after(0, lambda: done(found, errors))

        def done(found, errors):
            nonlocal all_samples
            projects.extend(new)
            all_samples = merge(all_samples + found)
            if not dest_var.get() and projects:
                dest_var.set(str(projects[0].parent / "Trumljud"))
            refresh()
            if errors:
                messagebox.showerror("Kunde inte läsa", "\n".join(errors))

        threading.Thread(target=work, daemon=True).start()

    def clear():
        nonlocal all_samples
        projects.clear()
        all_samples = []
        refresh()

    def do_copy():
        sel = selected()
        if not sel:
            messagebox.showinfo("Inget att kopiera", "Lägg till ett projekt först.")
            return
        if not dest_var.get():
            messagebox.showinfo("Målmapp saknas", "Välj en mapp att kopiera till.")
            return
        dest = Path(dest_var.get())
        copy_btn.state(["disabled"])
        status_var.set("Kopierar…")

        def work():
            try:
                res = copy_samples(sel, dest, subfolders_var.get())
                root.after(0, lambda: finished(res, None))
            except Exception as e:                          # noqa: BLE001
                root.after(0, lambda: finished(None, e))

        def finished(res, err):
            copy_btn.state(["!disabled"])
            refresh()
            if err:
                messagebox.showerror("Fel vid kopiering", str(err))
                return
            copied, skipped, missing = res
            msg = f"Kopierade {copied} ljud till\n{dest}"
            if skipped:
                msg += f"\n{skipped} fanns redan där"
            if missing:
                msg += f"\n{missing} hittades inte på disken"
            messagebox.showinfo("Klart", msg)
            os.startfile(dest) if sys.platform == "win32" else None

        threading.Thread(target=work, daemon=True).start()

    if dnd:
        drop.drop_target_register(DND_FILES)
        drop.dnd_bind("<<Drop>>", lambda e: add_projects(root.tk.splitlist(e.data)))
        tree.drop_target_register(DND_FILES)
        tree.dnd_bind("<<Drop>>", lambda e: add_projects(root.tk.splitlist(e.data)))

    refresh()
    if initial:
        add_projects(initial)
    root.mainloop()


if __name__ == "__main__":
    run_gui([Path(a) for a in sys.argv[1:]])
