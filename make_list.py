#!/usr/bin/env python3
import hashlib
import subprocess
import tkinter as tk
import zipfile
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

HERE = Path(__file__).resolve().parent
ZIPS = HERE / "zips"
LIST = HERE / "list.txt"
MODES = ("conflict", "team_conflict", "golden_gun", "black_box", "goldeneye", "heroes",
         "license_to_kill", "team_license_to_kill")
FIRST_FREE = 0x0200
LIMIT = 10 * 1024 * 1024


def aligned(data, key):
    at = data.find(key, 8)
    while at >= 0 and at % 4:
        at = data.find(key, at + 1)
    return at >= 0


def references(data, library):
    return [path for key, path in library.items() if aligned(data, key)]


def maps_of(pack):
    geometry = {p.read_bytes()[4:8]: p for p in pack.glob("mg_*.edb")}
    extra = {p.read_bytes()[4:8]: p for p in pack.glob("md_*.edb")}
    maps = {}
    for folder in (pack, *(pack / mode for mode in MODES)):
        for path in sorted(folder.glob("mt_*")):
            if path.suffix in (".edb", ".png", ".txt"):
                maps.setdefault(path.stem[3:], set()).add(path)
    for name, files in list(maps.items()):
        levels = [p for p in files if p.suffix == ".edb"]
        if not levels:
            del maps[name]
            continue
        for level in levels:
            for path in references(level.read_bytes(), {**geometry, **extra}):
                files.add(path)
                if path in geometry.values():
                    files.update(references(path.read_bytes(), extra))
    return maps


def write_zip(path, contents):
    path.parent.mkdir(exist_ok=True)
    part = path.with_suffix(".part")
    with zipfile.ZipFile(part, "w") as out:
        for name, data in sorted(contents.items()):
            info = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            out.writestr(info, data, compresslevel=9)
    part.replace(path)


def read_zip(path):
    with zipfile.ZipFile(path) as z:
        return {name: z.read(name) for name in z.namelist()}


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_list():
    listed = {}
    for line in LIST.read_text().splitlines() if LIST.exists() else ():
        fields = line.lstrip("#").split()
        if len(fields) == 3 and fields[0].endswith(".zip"):
            listed[fields[0]] = (not line.startswith("#"), int(fields[1]), fields[2])
    return listed


def level_hashes(path):
    with zipfile.ZipFile(path) as z:
        return [(name, z.open(name).read(8)[4:], z.getinfo(name).CRC)
                for name in sorted(z.namelist()) if name.endswith(".edb")]


def swap(data, old, new):
    out = bytearray(data)
    at = data.find(old, 4)
    while at >= 0:
        if at % 4 == 0:
            out[at:at + 4] = new
        at = data.find(old, at + 1)
    return bytes(out)


def free_hash(old, taken):
    for low in range(FIRST_FREE, 0x10000):
        new = old[:2] + low.to_bytes(2, "big")
        if new not in taken:
            return new
    raise ValueError(f"no free hash left for {old.hex()}")


def fix_clashes(listed):
    paths = sorted(ZIPS.glob("*.zip"))
    paths.sort(key=lambda path: listed.get(path.name, (0, 0, ""))[2] != sha256(path))
    levels = {path: level_hashes(path) for path in paths}
    taken = {key for found in levels.values() for _, key, _ in found}
    owner, fixed = {}, []
    for path in paths:
        changes = []
        for name, key, crc in levels[path]:
            if owner.setdefault(key, crc) != crc:
                new = free_hash(key, taken)
                taken.add(new)
                owner[new] = None
                changes.append((name, key, new))
        if changes:
            contents = read_zip(path)
            for name, old, new in changes:
                shared = not Path(name).name.startswith("mt_")
                for other in [n for n in contents if n.endswith(".edb")] if shared else [name]:
                    contents[other] = swap(contents[other], old, new)
                fixed.append(f"{path.stem}: {name} {old.hex()} -> {new.hex()}")
            write_zip(path, contents)
    return fixed


def git(*args):
    return subprocess.run(["git", "-C", str(HERE), *args], capture_output=True, text=True)


def stage(ticks):
    if git("rev-parse", "--git-dir").returncode:
        return "not a git folder, nothing staged"
    on = [f"zips/{name}" for name, active in ticks.items() if active and (ZIPS / name).exists()]
    off = [f"zips/{name}" for name, active in ticks.items() if not active]
    results = [git("add", "-f", "--", "list.txt", *on)]
    if off:
        results.append(git("rm", "-q", "-f", "--cached", "--ignore-unmatch", "--", *off))
    errors = [result.stderr.strip() for result in results if result.returncode]
    return errors[0] if errors else "ready to commit and push"


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("GEWII maps")
        self.geometry("520x480")
        self.ticks = {}
        self.listed = read_list()
        self.table = ttk.Treeview(self, columns=("on", "map", "size"), show="headings", selectmode="extended")
        for column, text, width in (("on", "Active", 60), ("map", "Map", 320), ("size", "Size", 100)):
            self.table.heading(column, text=text)
            self.table.column(column, width=width, anchor="w" if column == "map" else "center")
        self.table.tag_configure("big", foreground="#c04000")
        self.table.pack(fill="both", expand=True, padx=8, pady=8)
        self.table.bind("<ButtonRelease-1>", self.click)
        self.table.bind("<space>", lambda event: self.toggle(self.table.selection()))
        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=8)
        ttk.Button(bar, text="Add maps from a modpack...", command=self.add).pack(side="left")
        ttk.Button(bar, text="Save list.txt", command=self.save).pack(side="right")
        self.status = ttk.Label(self)
        self.status.pack(fill="x", padx=8, pady=8)
        self.refresh()

    def refresh(self):
        self.table.delete(*self.table.get_children())
        before, self.ticks = self.ticks, {}
        here = {path.name: path.stat().st_size for path in ZIPS.glob("*.zip")}
        for name in sorted({*here, *self.listed}):
            on, size, _ = self.listed.get(name, (False, 0, ""))
            size = here.get(name, size)
            self.ticks[name] = before.get(name, on)
            note = "" if name in here else " (zip not on this PC)"
            self.table.insert("", "end", iid=name, tags=("big",) if size > LIMIT else (),
                              values=("", name[:-4] + note, f"{size / 1048576:.1f} MB"))
        self.draw()

    def draw(self):
        for name, on in self.ticks.items():
            self.table.set(name, "on", "☑" if on else "☐")
        self.status["text"] = f"{sum(self.ticks.values())} of {len(self.ticks)} maps active"

    def click(self, event):
        if self.table.identify_region(event.x, event.y) == "cell" and self.table.identify_column(event.x) == "#1":
            self.toggle([self.table.identify_row(event.y)])

    def toggle(self, names):
        for name in names:
            self.ticks[name] = not self.ticks[name]
        self.draw()

    def add(self):
        chosen = filedialog.askdirectory(title="Modpack folder")
        if chosen:
            self.add_pack(Path(chosen))

    def add_pack(self, pack):
        maps = maps_of(pack)
        for name, files in sorted(maps.items()):
            self.status["text"] = f"Zipping {name}..."
            self.update()
            write_zip(ZIPS / f"{name}.zip", {p.relative_to(pack).as_posix(): p.read_bytes() for p in files})
        fixed = fix_clashes(self.listed)
        self.refresh()
        self.tell(fixed)
        if not maps:
            messagebox.showwarning("No maps", f"There are no mt_*.edb files in {pack}")

    def tell(self, fixed):
        if fixed:
            messagebox.showinfo("Shared hashes fixed", "\n".join(fixed[:20]))

    def problems(self):
        sizes = {name: (ZIPS / name).stat().st_size for name, on in self.ticks.items() if on and (ZIPS / name).exists()}
        return [f"{name} is {size / 1048576:.1f} MB, over the 10 MB limit" for name, size in sizes.items() if size > LIMIT]

    def save(self):
        fixed = fix_clashes(self.listed)
        self.refresh()
        self.tell(fixed)
        found = self.problems()
        if found and not messagebox.askyesno("Save anyway?", "\n".join(found[:12]) + "\n\nSave anyway?"):
            return
        lines = []
        for name, on in self.ticks.items():
            if (ZIPS / name).exists():
                size, digest = (ZIPS / name).stat().st_size, sha256(ZIPS / name)
            else:
                _, size, digest = self.listed[name]
            self.listed[name] = (on, size, digest)
            lines.append(f"{'' if on else '#'}{name} {size} {digest}\n")
        LIST.write_text("".join(lines), newline="\n")
        self.status["text"] = f"Saved list.txt: {sum(self.ticks.values())} of {len(self.ticks)} maps active, {stage(self.ticks)}"


if __name__ == "__main__":
    App().mainloop()
