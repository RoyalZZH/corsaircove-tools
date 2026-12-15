"""Technology selection grouped by source compass category and compass ring."""
from __future__ import annotations

import copy
from datetime import datetime
import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk


UNCLASSIFIED = "__unclassified__"
CATEGORY_ORDER = {"Notoriety": 0, "Empire": 1, "Sea": 2, "Wealth": 3}
RATE_KINDS = {
    "output_add", "output_percent", "output_multiplier", "speed_add",
    "speed_percent", "speed_multiplier", "cycle_multiplier",
    "production_speed", "production_efficiency", "productivity", "production_rate",
}


def read_current_technologies(dataset, game_dir=None):
    # Import lazily so opening the normal offline selector never inspects a process.
    from live_technology import read_current_technologies as read_live
    return read_live(dataset, game_dir=game_dir)


def _effects(record):
    levels = record.get("levels", [])
    if isinstance(levels, dict):
        levels = list(levels.values())
    for level in levels:
        if not isinstance(level, dict):
            continue
        effects = level.get("effects", [])
        if isinstance(effects, dict):
            effects = [effects]
        yield from (effect for effect in effects if isinstance(effect, dict))


class TechnologySelection:
    """Working copy; filters never modify selections or the owning app."""

    def __init__(self, records, levels, maximum, describe):
        self.records = {str(record["id"]): record for record in records}
        self.maximum = {key: maximum(record) for key, record in self.records.items()}
        self.describe = describe
        self.enabled, self.levels = {}, {}
        for key in self.records:
            limit = self.maximum[key]
            try:
                chosen = max(0, min(limit, int(levels.get(key, 0))))
            except (TypeError, ValueError):
                chosen = 0
            self.enabled[key] = chosen > 0
            self.levels[key] = chosen or (1 if limit else 0)

    @staticmethod
    def valid_ring(value):
        if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 5:
            return value
        return None

    @classmethod
    def locations(cls, record):
        source = record.get("compass_locations") or [{
            "category_id": record.get("compass_category_id"),
            "category_name": record.get("compass_category_name"),
            "ring": record.get("compass_ring"),
        }]
        result = []
        for location in source:
            identifier, name = location.get("category_id"), location.get("category_name")
            if identifier is None or not isinstance(name, str) or not name.strip():
                continue
            entry = str(identifier), name.strip(), cls.valid_ring(location.get("ring"))
            if entry not in result:
                result.append(entry)
        return result or [(UNCLASSIFIED, "未归类", None)]

    @staticmethod
    def category_order(identifier):
        return CATEGORY_ORDER.get(identifier, 99 if identifier == UNCLASSIFIED else 98)

    def categories(self):
        result = {}
        for record in self.records.values():
            for identifier, name, ring in self.locations(record):
                result[identifier] = name
        return sorted(result.items(), key=lambda item: (
            self.category_order(item[0]), item[1], item[0]))

    def set_enabled(self, identifier, enabled):
        self.enabled[identifier] = bool(enabled and self.maximum[identifier] > 0)
        if self.enabled[identifier] and self.levels[identifier] <= 0:
            self.levels[identifier] = 1

    def set_level(self, identifier, value):
        level = int(value)
        if not 1 <= level <= self.maximum[identifier]:
            raise ValueError("科技加成等级超出可用范围。")
        self.levels[identifier] = level

    def set_all(self, full):
        for identifier, limit in self.maximum.items():
            self.enabled[identifier] = bool(full and limit > 0)
            self.levels[identifier] = limit if full else (1 if limit else 0)

    def chosen(self):
        return {key: self.levels[key] for key in self.records if self.enabled[key]}

    def replace_from_snapshot(self, levels):
        """Replace only a complete, validated snapshot; never clamp unknown values."""
        if not isinstance(levels, dict) or set(levels) != set(self.records):
            raise ValueError("游戏科技与当前图鉴数据不匹配，请先更新游戏数据后重试。")
        for key, value in levels.items():
            if (not isinstance(value, int) or isinstance(value, bool)
                    or not 0 <= value <= self.maximum[key]):
                raise ValueError("读取到的科技等级超出当前数据范围，请更新游戏数据后重试。")
        self.enabled = {key: value > 0 for key, value in levels.items()}
        self.levels = {key: value or (1 if self.maximum[key] else 0)
                       for key, value in levels.items()}

    def visible_locations(self, *, category=None, ring=None, query="", selection="all", rate_only=False):
        needle = query.strip().casefold()
        found = []
        for key, record in self.records.items():
            if selection == "selected" and not self.enabled[key]:
                continue
            if selection == "unselected" and self.enabled[key]:
                continue
            if rate_only and not any(e.get("kind") in RATE_KINDS for e in _effects(record)):
                continue
            effect_text = self.describe(record, self.levels[key])
            searchable = " ".join(str(record.get(field, "")) for field in (
                "name", "name_en", "description")) + " " + effect_text
            if needle and needle not in searchable.casefold():
                continue
            for group, name, position in self.locations(record):
                if category is not None and category != group:
                    continue
                if ring is not None and (position if position is not None else "unknown") != ring:
                    continue
                found.append((key, group, name, position))
        return sorted(found, key=lambda entry: (
            self.category_order(entry[1]), entry[2], entry[3] or 99,
            str(self.records[entry[0]].get("name", entry[0])),
        ))

    def visible(self, **filters):
        return list(dict.fromkeys(entry[0] for entry in self.visible_locations(**filters)))


class TechnologyDialog(tk.Toplevel):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.model = TechnologySelection(
            owner.dataset.records["technologies"], owner.tech_levels,
            owner._technology_max, owner._technology_effect)
        self.title("建筑科技 · 分类与环位")
        self.geometry("1120x760")
        self.minsize(900, 560)
        self.transient(owner)
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        self.bind("<Escape>", lambda _event: self.cancel())
        self.category_var = tk.StringVar(self, value="全部类别")
        self.ring_var = tk.StringVar(self, value="全部环位")
        self.query_var = tk.StringVar(self)
        self.selection_var = tk.StringVar(self, value="全部状态")
        self.rate_only_var = tk.BooleanVar(self)
        self.summary_var = tk.StringVar(self)
        self.controls = {}
        self.effect_labels = []
        self.visible_ids = []
        self.group_labels = []
        self._pending_filter = None
        self._closed = False
        self._read_pending = False
        self._read_poll_id = None
        self._read_queue = queue.Queue()
        self.last_live_snapshot = None
        self._category_values = {"全部类别": None}
        for identifier, name in self.model.categories():
            label = name if name not in self._category_values else f"{name}（{identifier}）"
            self._category_values[label] = identifier

        container = ttk.Frame(self, padding=18)
        container.pack(fill="both", expand=True)
        ttk.Label(container, text="建筑科技", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            container,
            text="按游戏中的类别和第 1—5 环查找。环位是科技在罗盘上的位置；"
                 "右侧“加成等级”决定计算效果，两者互不替代。",
            wraplength=1040, style="Muted.TLabel").pack(anchor="w", pady=(5, 12))
        filters = ttk.Frame(container)
        filters.pack(fill="x", pady=(0, 8))
        ttk.Label(filters, text="类别").grid(row=0, column=0, sticky="w")
        category_box = ttk.Combobox(
            filters, textvariable=self.category_var, values=list(self._category_values),
            state="readonly", width=17)
        category_box.grid(row=0, column=1, padx=(5, 14))
        ttk.Label(filters, text="环位").grid(row=0, column=2)
        ring_box = ttk.Combobox(
            filters, textvariable=self.ring_var,
            values=["全部环位"] + [f"第 {n} 环" for n in range(1, 6)] + ["未标明环位"],
            state="readonly", width=12)
        ring_box.grid(row=0, column=3, padx=(5, 14))
        ttk.Label(filters, text="状态").grid(row=0, column=4)
        state_box = ttk.Combobox(
            filters, textvariable=self.selection_var, values=["全部状态", "已选", "未选"],
            state="readonly", width=10)
        state_box.grid(row=0, column=5, padx=(5, 14))
        ttk.Checkbutton(
            filters, text="仅产量/速度科技", variable=self.rate_only_var,
            command=self.apply_filter).grid(row=0, column=6, sticky="w")
        for box in (category_box, ring_box, state_box):
            box.bind("<<ComboboxSelected>>", lambda _event: self.apply_filter())
        search_row = ttk.Frame(container)
        search_row.pack(fill="x", pady=(0, 10))
        ttk.Label(search_row, text="名称 / 建筑 / 效果").pack(side="left")
        ttk.Entry(search_row, textvariable=self.query_var).pack(
            side="left", fill="x", expand=True, padx=10)
        ttk.Label(search_row, textvariable=self.summary_var).pack(side="right")
        viewport = ttk.Frame(container)
        viewport.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(viewport, background="#ffffff", highlightthickness=1,
                                highlightbackground="#dbe3e8")
        scrollbar = ttk.Scrollbar(viewport, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.body = ttk.Frame(self.canvas, padding=10)
        self.body_window = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.body.bind("<Configure>", lambda _event: self.canvas.configure(
            scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", self._resize_canvas)
        self.bind("<MouseWheel>", lambda event: self.canvas.yview_scroll(
            -int(event.delta / 120), "units"))
        self.live_status_var = tk.StringVar(self, value="一键读取当前建筑科技与替代建筑解锁；保存后自动优先选择本地生产路线。")
        self.live_status_label = ttk.Label(
            container, textvariable=self.live_status_var, style="Muted.TLabel", wraplength=830)
        self.live_status_label.pack(anchor="w", fill="x", pady=(8, 0))
        ttk.Label(
            container, text="“清空科技”和“科技全满”作用于全部科技，不受筛选限制。"
                            "保存后才应用到计算；取消保留原设置。",
            style="Muted.TLabel", wraplength=1040).pack(anchor="w", pady=(10, 6))
        footer = ttk.Frame(container)
        footer.pack(fill="x")
        self.clear_button = ttk.Button(footer, text="清空科技", command=lambda: self.set_all(False))
        self.clear_button.pack(side="left")
        self.max_button = ttk.Button(footer, text="科技全满", command=lambda: self.set_all(True))
        self.max_button.pack(side="left", padx=10)
        self.read_game_button = ttk.Button(footer, text="读取当前游戏科技", command=self.read_game)
        self.read_game_button.pack(side="left")
        self.save_button = ttk.Button(
            footer, text="保存科技设置", command=self.save, style="Accent.TButton")
        self.save_button.pack(side="right")
        self.cancel_button = ttk.Button(footer, text="取消", command=self.cancel)
        self.cancel_button.pack(side="right", padx=10)
        self.query_var.trace_add("write", self._schedule_filter)
        self.apply_filter()
        self.grab_set()

    def _schedule_filter(self, *_args):
        if self._pending_filter is not None:
            self.after_cancel(self._pending_filter)
        self._pending_filter = self.after(100, self.apply_filter)

    def _resize_canvas(self, event):
        self.canvas.itemconfigure(self.body_window, width=event.width)
        for label in self.effect_labels:
            label.configure(wraplength=max(220, event.width - 85))

    def apply_filter(self, *, reset_scroll=True):
        previous_scroll = self.canvas.yview()[0]
        if self._pending_filter is not None:
            self.after_cancel(self._pending_filter)
            self._pending_filter = None
        ring = self.ring_var.get()
        ring = "unknown" if ring == "未标明环位" else (
            int(ring.split()[1]) if ring.startswith("第 ") else None)
        locations = self.model.visible_locations(
            category=self._category_values[self.category_var.get()], ring=ring,
            query=self.query_var.get(),
            selection={"已选": "selected", "未选": "unselected"}.get(
                self.selection_var.get(), "all"),
            rate_only=self.rate_only_var.get())
        self.visible_ids = list(dict.fromkeys(entry[0] for entry in locations))
        for child in self.body.winfo_children():
            child.destroy()
        self.controls, self.group_labels, self.effect_labels = {}, [], []
        current_category, current_ring, section = None, object(), None
        for identifier, category, name, ring in locations:
            record = self.model.records[identifier]
            if category != current_category:
                section = ttk.LabelFrame(self.body, text=name, padding=10)
                section.pack(fill="x", pady=(0, 12))
                self.group_labels.append(name)
                current_category, current_ring = category, object()
            if ring != current_ring:
                label = f"第 {ring} 环" if ring is not None else "未标明环位"
                ttk.Label(section, text=label, style="Subtitle.TLabel").pack(
                    anchor="w", pady=(9, 5))
                self.group_labels.append(label)
                current_ring = ring
            row = ttk.Frame(section, padding=(3, 7))
            row.pack(fill="x")
            row.columnconfigure(0, weight=1)
            enabled = tk.BooleanVar(self, value=self.model.enabled[identifier])
            level = tk.StringVar(self, value=str(self.model.levels[identifier]))
            check = ttk.Checkbutton(row, text=str(record.get("name", identifier)),
                                    variable=enabled, width=24)
            check.configure(command=lambda key=identifier, var=enabled: self._toggle(key, var.get()))
            check.grid(row=0, column=0, sticky="w", padx=(0, 10))
            ttk.Label(row, text="加成等级").grid(row=0, column=1, padx=(0, 5))
            maximum = self.model.maximum[identifier]
            combo = ttk.Combobox(
                row, textvariable=level, values=list(range(1, maximum + 1)), width=4,
                state="readonly" if enabled.get() and not self._read_pending else "disabled")
            combo.grid(row=0, column=2, padx=(0, 12))
            combo.bind("<<ComboboxSelected>>",
                       lambda _event, key=identifier, var=level: self._level(key, var.get()))
            effect = self.owner._technology_effect(record, self.model.levels[identifier])
            if maximum <= 0:
                check.configure(state="disabled")
                effect = "未读取到可用加成等级，不能选择。"
            elif self._read_pending:
                check.configure(state="disabled")
            effect_label = ttk.Label(
                row, text=effect, wraplength=max(220, self.canvas.winfo_width() - 85))
            effect_label.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(5, 0))
            self.effect_labels.append(effect_label)
            self.controls[identifier] = {
                "check": check, "combo": combo, "enabled": enabled, "level": level,
                "effect": effect_label, "row": row}
        if not self.visible_ids:
            ttk.Label(self.body, text="没有符合筛选条件的科技。", padding=20).pack(anchor="w")
        self.summary_var.set(
            f"显示 {len(self.visible_ids)} / {len(self.model.records)} 项 · "
            f"已选 {len(self.model.chosen())} 项")
        self.body.update_idletasks()
        self.canvas.yview_moveto(0 if reset_scroll else previous_scroll)

    def _toggle(self, identifier, enabled):
        if self._read_pending:
            return
        self.model.set_enabled(identifier, enabled)
        self.apply_filter(reset_scroll=False)

    def _level(self, identifier, value):
        if self._read_pending:
            return
        self.model.set_level(identifier, value)
        self.apply_filter(reset_scroll=False)

    def set_all(self, full):
        if self._read_pending:
            return
        self.model.set_all(full)
        self.apply_filter(reset_scroll=False)

    def _set_read_pending(self, pending):
        self._read_pending = pending
        for button in (self.clear_button, self.max_button, self.save_button, self.read_game_button):
            button.configure(state="disabled" if pending else "normal")
        self.read_game_button.configure(text="正在读取…" if pending else "读取当前游戏科技")
        self.apply_filter(reset_scroll=False)

    def read_game(self):
        if self._closed or self._read_pending:
            return
        dataset = copy.deepcopy(self.owner.dataset.raw)
        game_dir = (getattr(self.owner, "settings", {}) or {}).get("game_dir")
        self._set_read_pending(True)
        self.live_status_var.set("正在读取运行中游戏的当前科技…")
        results = self._read_queue

        def worker():
            try:
                results.put((True, read_current_technologies(dataset, game_dir=game_dir)))
            except Exception as error:
                results.put((False, str(error) or type(error).__name__))

        threading.Thread(target=worker, name="FleetAtlas-ReadTechnology", daemon=True).start()
        self._read_poll_id = self.after(50, self._poll_game_read)

    def _poll_game_read(self):
        self._read_poll_id = None
        if self._closed:
            return
        try:
            success, result = self._read_queue.get_nowait()
        except queue.Empty:
            self._read_poll_id = self.after(50, self._poll_game_read)
            return
        if success:
            try:
                if "unlocked_buildings" in result:
                    unlocked = result["unlocked_buildings"]
                    if not isinstance(unlocked, list) or any(not isinstance(key, str) for key in unlocked):
                        raise ValueError("读取的建筑解锁状态不完整，已保留原选择。")
                self.model.replace_from_snapshot(result.get("levels"))
            except (ValueError, TypeError, AttributeError) as error:
                success, result = False, str(error)
        self._set_read_pending(False)
        if not success:
            self.live_status_var.set("读取失败，已保留读取前的科技选择。")
            messagebox.showerror("无法读取当前游戏科技", result, parent=self)
            return
        self.last_live_snapshot = result
        try:
            read_time = datetime.fromisoformat(result["read_at"]).astimezone().strftime("%H:%M:%S")
        except (KeyError, TypeError, ValueError):
            read_time = datetime.now().strftime("%H:%M:%S")
        self.live_status_var.set(
            f"已读取当前游戏：已启用 {len(self.model.chosen())} / {len(self.model.records)} 项"
            f"（{read_time}）。保存后应用科技并自动选择生产路线。")

    def destroy(self):
        if self._closed:
            return
        self._closed = True
        if self._pending_filter is not None:
            self.after_cancel(self._pending_filter)
            self._pending_filter = None
        if self._read_poll_id is not None:
            self.after_cancel(self._read_poll_id)
            self._read_poll_id = None
        super().destroy()

    def _close(self):
        self.destroy()

    def cancel(self):
        self._close()

    def save(self):
        if self._read_pending:
            return
        apply_configuration = getattr(self.owner, "_apply_technology_configuration", None)
        if callable(apply_configuration):
            try:
                apply_configuration(self.model.chosen(), self.last_live_snapshot)
            except (ValueError, TypeError) as error:
                messagebox.showerror("无法应用科技设置", str(error), parent=self)
                return
        else:
            self.owner.tech_levels = self.model.chosen()
        self.owner._refresh_tech_button()
        self.owner._mark_result_stale()
        self._close()


def show_technology_dialog(owner):
    if not getattr(owner.dataset, "loaded", True):
        messagebox.showinfo("尚无数据", "请先读取游戏目录。", parent=owner)
        return None
    return TechnologyDialog(owner)
