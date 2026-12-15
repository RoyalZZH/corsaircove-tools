"""Fleet picker grouped by verified compass unlock locations."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk


CATEGORIES = (("Notoriety", "恶名"), ("Empire", "帝国"), ("Sea", "航海"), ("Wealth", "财富"))
CATEGORY_ORDER = {key: index for index, (key, _) in enumerate(CATEGORIES)}


class FleetGroupedTable(ttk.Frame):
    """Filters change the visible ships, never the owning fleet quantities."""

    def __init__(self, master):
        super().__init__(master)
        self.entries = {}
        self.visible_ids = []
        self.group_nodes = {}
        self.open_state = {}
        self.spec = [("name", "舰船", 185), ("tier", "最高船员", 125), ("count", "数量", 65)]
        self.category_var = tk.StringVar(self, "全部类别")
        self.ring_var = tk.StringVar(self, "全部环位")
        self.query_var = tk.StringVar(self)
        self.summary_var = tk.StringVar(self, "尚无舰船数据")
        self.category_ids = {"全部类别": None, **{name: key for key, name in CATEGORIES}}
        filters = ttk.Frame(self)
        filters.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 5))
        filters.columnconfigure(0, weight=1)
        filters.columnconfigure(1, weight=1)
        self.category_combo = ttk.Combobox(filters, textvariable=self.category_var,
            values=list(self.category_ids), state="readonly", width=13)
        self.category_combo.grid(row=0, column=0, sticky="ew", padx=(0, 5))
        self.ring_combo = ttk.Combobox(filters, textvariable=self.ring_var,
            values=("全部环位", "第 1 环", "第 2 环", "第 3 环", "第 4 环", "第 5 环", "无环位"),
            state="readonly", width=12)
        self.ring_combo.grid(row=0, column=1, sticky="ew")
        search = ttk.Frame(self)
        search.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 5))
        ttk.Label(search, text="查找舰船").pack(side="left")
        self.search_entry = ttk.Entry(search, textvariable=self.query_var, width=10)
        self.search_entry.pack(side="left", fill="x", expand=True, padx=6)
        ttk.Button(search, text="清空筛选", command=self.reset_filters, style="Compact.TButton").pack(side="right")
        self.tree = ttk.Treeview(self, columns=("tier", "count"), show="tree headings",
                                 height=7, style="Fleet.Treeview", selectmode="browse")
        self.tree.heading("#0", text="舰船 / 罗盘解锁位置")
        self.tree.column("#0", width=185, minwidth=135, stretch=True)
        self.tree.heading("tier", text="最高船员")
        self.tree.column("tier", width=125, minwidth=90, stretch=False)
        self.tree.heading("count", text="数量")
        self.tree.column("count", width=65, minwidth=55, stretch=False, anchor="center")
        vertical = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        horizontal = ttk.Scrollbar(self, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.tree.grid(row=2, column=0, sticky="nsew")
        vertical.grid(row=2, column=1, sticky="ns")
        horizontal.grid(row=3, column=0, sticky="ew")
        footer = ttk.Frame(self)
        footer.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(3, 0))
        ttk.Label(footer, textvariable=self.summary_var, style="Muted.TLabel").pack(side="left")
        ttk.Button(footer, text="折叠", command=lambda: self.set_expanded(False), style="Compact.TButton").pack(side="right")
        ttk.Button(footer, text="展开", command=lambda: self.set_expanded(True), style="Compact.TButton").pack(side="right", padx=4)
        self.location_var = tk.StringVar(self, "按游戏罗盘分类；双击舰船修改数量。")
        self.location_label = ttk.Label(self, textvariable=self.location_var, style="Muted.TLabel", wraplength=370)
        self.location_label.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(3, 0))
        self.bind("<Configure>", lambda event: self.location_label.configure(wraplength=max(200, event.width - 10)))
        self.tree.tag_configure("category", background="#deebf2")
        self.tree.tag_configure("ring", background="#edf3f7")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        self.category_combo.bind("<<ComboboxSelected>>", lambda _event: self.refresh())
        self.ring_combo.bind("<<ComboboxSelected>>", lambda _event: self.refresh())
        self.query_var.trace_add("write", lambda *_: self.refresh())
        self.tree.bind("<Control-c>", self.copy_selection)
        self.tree.bind("<<TreeviewSelect>>", self.describe_selection)

    @staticmethod
    def locations(record):
        result = []
        for location in record.get("compass_locations", []):
            category = location.get("category_id")
            name = location.get("category_name")
            ring = location.get("ring")
            if not category or not isinstance(name, str) or not name.strip():
                continue
            if not isinstance(ring, int) or isinstance(ring, bool) or not 1 <= ring <= 5:
                ring = None
            entry = str(category), name.strip(), ring
            if entry not in result:
                result.append(entry)
        if not result and record.get("availability") == "initial_unlock":
            result.append(("__initial__", "初始解锁", None))
        if not result and record.get("availability") == "initial_available":
            result.append(("__initial_available__", "初始可见", None))
        return sorted(result, key=lambda entry: (CATEGORY_ORDER.get(entry[0], 98), entry[0], entry[2] or 99))

    def populate_ships(self, entries):
        self.entries = {entry["id"]: entry for entry in entries}
        self.category_ids = {"全部类别": None, **{name: key for key, name in CATEGORIES}}
        for entry in self.entries.values():
            for category, name, _ring in self.locations(entry["record"]):
                self.category_ids.setdefault(name, category)
        if any(not self.locations(entry["record"]) for entry in self.entries.values()):
            self.category_ids["未归类"] = "__unclassified__"
        self.category_combo.configure(values=list(self.category_ids))
        if self.category_var.get() not in self.category_ids:
            self.category_var.set("全部类别")
        self.refresh()

    def refresh(self):
        selected = self.tree.selection()
        scroll = self.tree.yview()[0]
        for node in self.group_nodes.values():
            if self.tree.exists(node):
                self.open_state[node] = bool(self.tree.item(node, "open"))
        self.tree.delete(*self.tree.get_children())
        self.group_nodes = {}
        self.visible_ids = []
        category_filter = self.category_ids.get(self.category_var.get())
        ring_filter = self.ring_var.get()
        needle = self.query_var.get().strip().casefold()
        grouped = {}
        names = dict(CATEGORIES)
        for key, entry in self.entries.items():
            record = entry["record"]
            searchable = " ".join(str(record.get(field, "")) for field in ("name", "name_en", "id"))
            if needle and needle not in (searchable + " " + entry["label"] + " " + str(entry["tier"])).casefold():
                continue
            locations = self.locations(record) or [("__unclassified__", "未归类", None)]
            matches = [location for location in locations if
                       (category_filter is None or location[0] == category_filter) and
                       (ring_filter == "全部环位" or
                        (ring_filter == "无环位" and location[2] is None) or
                        ring_filter == f"第 {location[2]} 环")]
            if not matches:
                continue
            category, name, ring = matches[0]
            names[category] = name
            grouped.setdefault(category, {}).setdefault(ring, []).append(key)
        category_keys = list(grouped)
        if category_filter is None and ring_filter == "全部环位" and not needle:
            category_keys = list(dict.fromkeys([key for key, _name in CATEGORIES] + category_keys))
        for category in sorted(category_keys, key=lambda key: (CATEGORY_ORDER.get(key, 99), key)):
            category_node = f"category:{category}"
            self.tree.insert("", "end", iid=category_node, text=names[category],
                             tags=("category",), open=self.open_state.get(category_node, True))
            self.group_nodes[(category, None)] = category_node
            rings = grouped.get(category, {})
            ring_keys = list(rings)
            if category in CATEGORY_ORDER and ring_filter == "全部环位" and not needle:
                ring_keys = list(dict.fromkeys(range(1, 6))) + ([None] if None in rings else [])
            for ring in sorted(ring_keys, key=lambda value: value or 99):
                ring_node = f"ring:{category}:{ring}"
                members = rings.get(ring, [])
                text = f"第 {ring} 环" if ring is not None else (
                    "初始可用" if category == "__initial__" else
                    "解锁待核实" if category == "__initial_available__" else "环位未标注")
                self.tree.insert(category_node, "end", iid=ring_node,
                    text=f"{text}（{len(members)}）", tags=("ring",),
                    open=self.open_state.get(ring_node, True))
                self.group_nodes[(category, ring or "unknown")] = ring_node
                for key in members:
                    entry = self.entries[key]
                    self.tree.insert(ring_node, "end", iid=key, text=entry["label"],
                                     values=(entry["tier"] or "—", entry["count"]))
                    self.visible_ids.append(key)
        if selected and selected[0] in self.visible_ids:
            self.tree.selection_set(selected[0])
        self.tree.yview_moveto(scroll)
        self.summary_var.set(f"显示 {len(self.visible_ids)} / {len(self.entries)} 种")
        self.describe_selection()

    def describe_selection(self, _event=None):
        selected = self.tree.selection()
        if not selected or selected[0] not in self.entries:
            self.location_var.set("按游戏罗盘分类；双击舰船修改数量。")
            return
        record = self.entries[selected[0]]["record"]
        locations = self.locations(record)
        if record.get("availability") == "initial_available" and not record.get("compass_locations"):
            self.location_var.set("初始可见；未定位到罗盘解锁位置，是否已解锁待核实。")
        elif locations:
            self.location_var.set("解锁位置：" + "；".join(
                f"{name} · 第 {ring} 环" if ring is not None else name
                for _category, name, ring in locations))
        else:
            self.location_var.set("未定位到罗盘类别与环位。")

    def reset_filters(self):
        self.category_var.set("全部类别")
        self.ring_var.set("全部环位")
        self.query_var.set("")
        self.refresh()

    def set_expanded(self, value):
        for node in self.group_nodes.values():
            self.tree.item(node, open=value)
            self.open_state[node] = value

    def copy_selection(self, _event=None):
        selected = self.tree.selection()
        if selected and selected[0] in self.entries:
            entry = self.entries[selected[0]]
            self.clipboard_clear()
            self.clipboard_append("\t".join(map(str, (entry["label"], entry["tier"], entry["count"]))))
        return "break"
