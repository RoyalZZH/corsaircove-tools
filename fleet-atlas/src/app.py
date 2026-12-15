"""Offline fleet and production reference for Corsair Cove.

The UI deliberately keeps the game importer and calculation engine behind small
adapters. It never opens game files for writing.
"""
from __future__ import annotations

import csv
import importlib
import inspect
import json
import math
import os
from pathlib import Path
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Any


APP_NAME = "纵横密湾 · 舰队与产业图鉴"
APP_VERSION = "1.7.0"
BASE_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
DATA_DIR = BASE_DIR / "data"
CACHE_PATH = DATA_DIR / "dataset.json"
SETTINGS_PATH = DATA_DIR / "settings.json"
BUNDLED_CACHE_PATH = Path(getattr(sys, "_MEIPASS", BASE_DIR)) / "data" / "dataset.json"
FONT = "Microsoft YaHei UI"
COLORS = {
    "bg": "#f1f5f8", "surface": "#ffffff", "ink": "#163347",
    "muted": "#607486", "accent": "#176a85", "line": "#d8e3eb",
    "nav": "#12374a", "green": "#23735f", "warn": "#8c5d10",
}


def atomic_json(path: Path, value: Any) -> None:
    """Write settings/cache without replacing the previous file on failure."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".pending")
    try:
        with temp.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass


def read_json(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    with path.open("r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def display(value: Any, empty: str = "—") -> str:
    if value is None or value == "":
        return empty
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, float):
        if not math.isfinite(value):
            return "无法计算"
        return f"{value:,.4f}".rstrip("0").rstrip(".")
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def first(row: dict, *keys: str, default: Any = None) -> Any:
    for key in keys:
        value = row.get(key)
        if value is not None and value != "":
            return value
    return default


def named(row: dict) -> str:
    value = first(row, "name_zh", "display_name", "name", "title", "label", "id", default="未命名")
    if isinstance(value, dict):
        value = first(value, "zh_CN", "zh-Hans", "zh", "en", "text", default=str(value))
    return str(value)


def row_id(row: dict) -> str:
    return str(first(row, "id", "key", "asset_id", "name", default=named(row)))


def record_list(value: Any) -> list[dict]:
    if isinstance(value, dict):
        output = []
        for key, item in value.items():
            if isinstance(item, dict):
                record = dict(item)
                record.setdefault("id", str(key))
                output.append(record)
        return output
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    return []


class Dataset:
    """Read-only view; retain unrecognised game fields for the raw-data panel."""

    CATEGORIES = (
        ("resources", "资源与物品", ("resources", "goods", "items")),
        ("recipes", "生产链与配方", ("recipes", "production_recipes", "productions")),
        ("buildings", "产业与建筑", ("buildings", "industries")),
        ("pirates", "海盗与船员", ("pirates", "crew", "crew_types", "population")),
        ("captains", "船长", ("captains",)),
        ("ships", "船只", ("ships", "ship_types")),
        ("technologies", "建筑科技", ("technologies", "technologies_production", "techs")),
    )

    def __init__(self, raw: dict | None = None):
        self.raw = raw or {}
        source = self.raw.get("data", self.raw)
        if not isinstance(source, dict):
            source = self.raw
        self.meta = first(self.raw, "meta", "metadata", "source", default={})
        if not isinstance(self.meta, dict):
            self.meta = {"source": self.meta}
        self.records: dict[str, list[dict]] = {}
        self.by_id: dict[str, dict] = {}
        self.category_by_id: dict[str, str] = {}
        for category, _label, aliases in self.CATEGORIES:
            self.records[category] = []
            for alias in aliases:
                if alias in source:
                    self.records[category] = record_list(source[alias])
                    break
            for record in self.records[category]:
                identifier = row_id(record)
                self.by_id.setdefault(identifier, record)
                self.category_by_id.setdefault(identifier, category)

    @property
    def loaded(self) -> bool:
        return any(self.records.values())

    def label(self, identifier: Any) -> str:
        if isinstance(identifier, dict):
            return named(identifier)
        key = str(identifier)
        return named(self.by_id[key]) if key in self.by_id else key

    def pairs_text(self, value: Any) -> str:
        if not value:
            return "—"
        if isinstance(value, dict):
            return "、".join(f"{self.label(key)} × {display(amount)}" for key, amount in value.items())
        if isinstance(value, list):
            parts = []
            for item in value:
                if isinstance(item, dict):
                    resource = first(item, "resource_id", "resource", "item_id", "item", "id", "name", default="?")
                    amount = first(item, "amount", "quantity", "count", "value", "per_minute", "rate_per_minute", default="")
                    parts.append(f"{self.label(resource)} × {display(amount)}")
                else:
                    parts.append(str(item))
            return "、".join(parts)
        return display(value)


FIELD_NAMES = {
    "id": "内部编号", "name": "名称", "name_zh": "中文名称",
    "name_en": "英文名称", "display_name": "显示名称", "description": "说明",
    "category": "分类", "type": "类型", "tier": "等级", "level": "等级",
    "capacity": "容量", "crew_capacity": "船员上限", "max_crew": "船员上限",
    "crew_tier": "船员等级", "max_crew_tier": "最高船员等级",
    "crew_type": "船员类型", "crew_type_id": "船员类型",
    "crew": "船员", "pirate_id": "海盗类型", "speed": "速度",
    "hitpoints": "耐久", "health": "耐久", "cargo_capacity": "货舱容量",
    "cargo_slots": "货舱槽位", "storage": "储量", "price": "价格",
    "inputs": "每游戏分钟投入", "outputs": "每游戏分钟产出", "cost": "建造成本",
    "build_cost": "建造成本", "construction_cost": "建造成本",
    "cycle_seconds": "统计基准（秒）", "duration": "周期", "duration_seconds": "周期（秒）",
    "production_time": "生产时间", "building_id": "生产建筑",
    "building": "生产建筑", "workforce": "所需劳动力", "workers": "所需劳动力",
    "needs": "需求", "consumption": "消耗", "consumption_per_minute": "每分钟消耗",
    "requirements": "前置条件", "unlock": "解锁条件", "unlocks": "解锁内容",
    "source": "数据来源", "source_file": "来源文件", "asset": "游戏资源",
    "asset_path": "游戏资源路径", "notes": "备注", "warning": "注意",
    "verified": "已核实", "is_optional": "可选", "population_tier": "人口等级",
    "resource_id": "资源", "amount": "数量", "rate_per_minute": "每分钟需求",
    "playable": "玩家可用", "construction": "建造成本", "evidence": "数据依据",
    "max_level": "最高科技等级", "levels": "各级科技效果", "effects": "效果",
    "curve": "人数与需求曲线", "recipe_ids": "可用配方",
    "total_crew_capacity": "单船满员人数", "crew_slots": "可选船员与人数配额",
    "hiring_cost": "招募成本", "is_need": "是否属于人口需求",
    "consumption_curve": "人数与每分钟需求", "distributor_building_id": "需求配送建筑",
    "maximum_amount": "最大数量", "resource_category": "游戏分类编号", "weight": "重量",
    "raid_good": "劫掠物资", "production_rule_ids": "关联生产规则",
    "required_building_ids": "所需建筑", "related_building_ids": "关联建筑",
    "configs": "建筑配置", "needs_explicit": "是否显式设置需求", "active": "当前配方启用",
    "default": "默认配方", "rule_id": "生产规则编号", "rate_evidence": "速率依据",
    "tier_id": "船只等级条目", "role_id": "船只定位条目", "stats": "船只属性",
    "level_mode": "科技等级应用方式", "applicable": "包含可识别效果",
    "ShipHealth": "船体耐久", "CrewHealth": "船员耐久",
    "DamageToShipHealth": "对船体伤害", "DamageToCrewHealth": "对船员伤害",
    "Speed": "速度（原始值）", "Maneuverability": "机动性（原始值）", "Armor": "护甲（原始值）",
    "ConstructionDuration": "建造时长", "ConstructionCost": "建造成本",
    "bShowConstructionBillboard": "显示建造标牌", "class": "配置类型",
    "native_class": "原生类型", "properties": "配置内容", "template": "模板",
    "unlock_sources": "解锁来源", "initial_availability": "初始可用情况", "availability": "获取条件",
    "compass_locations": "科技树位置", "compass_category_id": "科技类别编号",
    "compass_category_name": "科技类别", "compass_ring": "所在环数",
    "category_id": "类别编号", "category_name": "类别名称", "ring": "所在环数",
    "layout_slot": "游戏布局槽位",
    "enabled": "可用于计算", "is_default": "默认配方",
    "menu_categories": "游戏建造菜单分类",
    "raw": "原始字段",
}

CATEGORY_NAMES = {
    "Crew": "船员", "Resource": "资源", "CommunityPoint": "社区点数",
    "ProductionWorker": "产业工人", "ConstructionWorker": "建筑工人",
    "Fetcher": "搬运工", "Idle": "闲置人口", "production": "生产建筑",
    "other": "其他建筑", "captain": "船长", "enemy": "敌方人物",
    "distribution_without_output_item": "配送设施规则",
}


def _import_module(name: str):
    try:
        return importlib.import_module(name)
    except ImportError as error:
        raise RuntimeError(f"缺少程序组件 {name}。请使用完整的程序文件夹。\n{error}") from error


def import_dataset(game_dir: str, progress) -> dict:
    """Stable importer entrypoint; also accepts the common import_game alias."""
    module = _import_module("data_import")
    function = getattr(module, "import_game_data", None) or getattr(module, "import_game", None)
    if not callable(function):
        raise RuntimeError("数据读取组件未提供 import_game_data 接口。")
    parameters = inspect.signature(function).parameters
    kwargs = {}
    if "progress" in parameters:
        kwargs["progress"] = progress
    elif "progress_callback" in parameters:
        kwargs["progress_callback"] = progress
    result = function(str(game_dir), **kwargs)
    if not isinstance(result, dict):
        raise ValueError("数据读取组件未返回有效的数据集。")
    model = Dataset(result)
    if not model.loaded or not model.records["ships"] or not model.records["resources"]:
        raise ValueError("导入的数据缺少船只或资源，未替换原有缓存。")
    return result


def compute_fleet(dataset: dict, fleet: dict, options: dict) -> dict:
    module = _import_module("calculator")
    function = getattr(module, "calculate_fleet", None) or getattr(module, "calculate", None)
    if not callable(function):
        raise RuntimeError("计算组件未提供 calculate_fleet 接口。")
    parameters = inspect.signature(function).parameters
    if "options" in parameters:
        result = function(dataset, fleet, options=options)
    else:
        kwargs = {key: value for key, value in options.items() if key in parameters}
        result = function(dataset, fleet, **kwargs)
    if hasattr(result, "to_dict"):
        result = result.to_dict()
    if not isinstance(result, dict):
        raise ValueError("计算组件未返回有效结果。")
    return result


class Table(ttk.Frame):
    def __init__(self, master, columns, *, height=12):
        super().__init__(master)
        self.spec = columns
        self.tree = ttk.Treeview(self, columns=[key for key, _title, _width in columns], show="headings", height=height)
        for key, title, width in columns:
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, minwidth=65, anchor="w", stretch=True)
        vertical = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        horizontal = ttk.Scrollbar(self, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.tree.tag_configure("odd", background="#f3f7fa")
        self.tree.bind("<Control-c>", self.copy_selection)

    def populate(self, rows: list[tuple], ids: list[str] | None = None):
        self.tree.delete(*self.tree.get_children())
        for index, values in enumerate(rows):
            kwargs = {"values": [display(item) for item in values], "tags": ("odd",) if index % 2 else ()}
            if ids is not None:
                kwargs["iid"] = ids[index]
            self.tree.insert("", "end", **kwargs)

    def copy_selection(self, _event=None):
        selected = self.tree.selection()
        if selected:
            text = "\n".join("\t".join(str(item) for item in self.tree.item(iid, "values")) for iid in selected)
            self.clipboard_clear()
            self.clipboard_append(text)
        return "break"


class ProductionGroupedTable(ttk.Frame):
    """A view over the full production ledger; filtering never changes exports."""

    UNKNOWN_ID = "__uncategorized__"
    RELATION_COLORS = {"upstream": "#dceeff", "downstream": "#eee2fa", "both": "#dceeff"}

    def __init__(self, master, columns, *, height=7, on_detail=None):
        super().__init__(master)
        self.spec = columns
        self.on_detail = on_detail
        self.entries = []
        self.production_chains = []
        self.chain_entries = []
        self.chain_nodes = {}
        self.resource_nodes = {}
        self.reference_nodes = {}
        self.categories = {}
        self.group_nodes = {}
        self.entry_nodes = {}
        self.open_state = {}
        self.sort_state = None
        self.filter_ids = {"全部": None}
        self.related_nodes = {"upstream": set(), "downstream": set(), "both": set()}
        self.relation_base_tags = {}
        toolbar = ttk.Frame(self)
        toolbar.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 3))
        toolbar.columnconfigure(2, weight=1)
        ttk.Label(toolbar, text="展示方式").grid(row=0, column=0, sticky="w")
        self.view_mode = tk.StringVar(value="按总数")
        self.view_combo = ttk.Combobox(toolbar, textvariable=self.view_mode, values=["按总数", "按生产链"], state="readonly", width=14)
        self.view_combo.grid(row=0, column=1, sticky="w", padx=(8, 14))
        self.view_combo.bind("<<ComboboxSelected>>", lambda _event: self.refresh())
        self.category_label = ttk.Label(toolbar, text="游戏分类")
        self.category_label.grid(row=1, column=0, sticky="w", pady=(4, 0))
        self.category_filter = tk.StringVar(value="全部")
        self.category_combo = ttk.Combobox(toolbar, textvariable=self.category_filter, values=["全部"], state="readonly", width=14)
        self.category_combo.grid(row=1, column=1, sticky="w", padx=(8, 14), pady=(4, 0))
        self.category_combo.bind("<<ComboboxSelected>>", lambda _event: self.refresh())
        self.visible_summary = tk.StringVar(value="尚无生产方案")
        ttk.Label(toolbar, textvariable=self.visible_summary, style="Muted.TLabel").grid(row=0, column=2, sticky="e")
        actions = ttk.Frame(toolbar)
        actions.grid(row=1, column=2, sticky="e", pady=(4, 0))
        ttk.Button(actions, text="全部展开", command=lambda: self.set_expanded(True), style="Compact.TButton").pack(side="left", padx=(0, 8))
        ttk.Button(actions, text="全部折叠", command=lambda: self.set_expanded(False), style="Compact.TButton").pack(side="left")
        self.relation_legend = ttk.Frame(toolbar)
        self.relation_legend.grid(row=2, column=0, columnspan=3, sticky="w", pady=(4, 0))
        for role, label in (("upstream", " 原料来源（浅蓝） "), ("downstream", " 产品去向（浅紫） ")):
            tk.Label(self.relation_legend, text=label, background=self.RELATION_COLORS[role], foreground=COLORS["ink"], font=(FONT, 9)).pack(side="left", padx=(0, 6))
        ttk.Label(self.relation_legend, text="点击建筑查看；双向时浅蓝", style="Muted.TLabel", font=(FONT, 9)).pack(side="left")
        self.tree = ttk.Treeview(self, columns=[key for key, _title, _width in columns], show="tree headings", height=height, style="Production.Treeview", selectmode="browse")
        ttk.Style(self).map("Production.Treeview", background=[("selected", "#357797")], foreground=[("selected", "#ffffff")])
        self.tree.configure(displaycolumns=[key for key, _title, _width in columns if key not in ("rate", "theory", "workers")])
        self.tree.heading("#0", text="游戏分类")
        self.tree.column("#0", width=145, minwidth=105, anchor="w", stretch=False)
        for key, title, width in columns:
            self.tree.heading(key, text=title, command=lambda column=key: self.sort_by(column))
            self.tree.column(key, width=width, minwidth=65, anchor="w", stretch=True)
        vertical = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        horizontal = ttk.Scrollbar(self, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.tree.grid(row=1, column=0, sticky="nsew")
        vertical.grid(row=1, column=1, sticky="ns")
        horizontal.grid(row=2, column=0, sticky="ew")
        self.detail_note = tk.StringVar(value="按游戏建造菜单分组；点击表头可在各类别内排序。CSV 始终导出全部生产行。")
        self.note_label = ttk.Label(self, textvariable=self.detail_note, style="Muted.TLabel", wraplength=1200)
        self.note_label.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        self.rowconfigure(1, weight=1)
        self.columnconfigure(0, weight=1)
        self.tree.tag_configure("group", background="#deebf2", font=(FONT, 10, "bold"))
        self.tree.tag_configure("resource", background="#edf3f7", font=(FONT, 10, "bold"))
        self.tree.tag_configure("reference", foreground="#586c79")
        self.tree.tag_configure("odd", background="#f3f7fa")
        for role, color in self.RELATION_COLORS.items():
            self.tree.tag_configure("relation_" + role, background=color)
        self.tree.bind("<<TreeviewSelect>>", self._selection_changed)
        self.tree.bind("<Double-1>", self._open_detail)
        self.tree.bind("<Control-c>", self.copy_selection)
        self.bind("<Configure>", self._resize_note)

    def _resize_note(self, event):
        self.note_label.configure(wraplength=max(240, event.width - 15))
        # Small windows reserve vertical space for actual production rows.
        # Primary and secondary memberships remain available in row details.
        if event.height < 190:
            self.note_label.grid_remove()
        else:
            self.note_label.grid()

    @staticmethod
    def _order(category):
        value = category.get("order")
        return float(value) if isinstance(value, (int, float)) and math.isfinite(value) else 1e9

    def populate_production(self, entries, catalogue, chains=None):
        """Entries are one per calculator row, regardless of menu memberships."""
        old_filter_id = self.filter_ids.get(self.category_filter.get())
        self.categories = {}
        for category in record_list(catalogue):
            if category.get("id") and category.get("name"):
                self.categories[str(category["id"])] = dict(category)
        def normalize(item, index):
            memberships = []
            seen = set()
            for category in item.get("categories") or []:
                if not isinstance(category, dict) or not category.get("id"):
                    continue
                identifier = str(category["id"])
                resolved = {**self.categories.get(identifier, {}), **category}
                resolved["id"] = identifier
                if not resolved.get("name") or identifier in seen:
                    continue
                self.categories.setdefault(identifier, resolved)
                memberships.append(resolved)
                seen.add(identifier)
            memberships.sort(key=self._order)
            if not memberships:
                unknown = {"id": self.UNKNOWN_ID, "name": "未归类", "order": float("inf")}
                self.categories[self.UNKNOWN_ID] = unknown
                memberships = [unknown]
            return {**item, "index": index, "categories": memberships, "category_id": memberships[0]["id"]}
        self.entries = [normalize(item, index) for index, item in enumerate(entries)]
        self.production_chains = []
        self.chain_entries = []
        for index, chain in enumerate(chains or []):
            chain_record = {**chain, "index": index}
            chain_record["entries"] = []
            for item in chain.get("entries", []):
                entry = normalize(item, len(self.chain_entries))
                entry["chain"] = {key: chain_record.get(key) for key in ("resource_id", "resource_name", "per_minute")}
                entry["chain_id"] = chain_record.get("resource_id") or f"chain:{index}"
                chain_record["entries"].append(entry)
                self.chain_entries.append(entry)
            self.production_chains.append(chain_record)
        self.open_state = {}
        self.filter_ids = {"全部": None}
        for identifier in self._category_order():
            label = str(self.categories[identifier]["name"])
            if label in self.filter_ids:
                label += f"（{len(self.filter_ids)}）"
            self.filter_ids[label] = identifier
        self.category_combo.configure(values=list(self.filter_ids))
        chosen = next((label for label, identifier in self.filter_ids.items() if identifier == old_filter_id), "全部")
        self.category_filter.set(chosen)
        self.refresh(capture_open=False)

    def _category_order(self):
        return sorted(self.categories, key=lambda identifier: (identifier == self.UNKNOWN_ID, self._order(self.categories[identifier]), list(self.categories).index(identifier)))

    def _ordered_entries(self, category_id, ledger=None):
        entries = [entry for entry in (self.entries if ledger is None else ledger) if entry["category_id"] == category_id]
        return self._sort_entries(entries)

    def _sort_entries(self, entries):
        if self.sort_state is None:
            return entries
        column, reverse = self.sort_state
        column_index = [item[0] for item in self.spec].index(column)
        present = [entry for entry in entries if entry["values"][column_index] is not None]
        missing = [entry for entry in entries if entry["values"][column_index] is None]
        def value_key(entry):
            value = entry["values"][column_index]
            return (0, value) if isinstance(value, (int, float)) else (1, str(value).casefold())
        return sorted(present, key=value_key, reverse=reverse) + missing

    def refresh(self, *, capture_open=True):
        self._clear_relation_highlights()
        if capture_open:
            for identifier, node in self.group_nodes.items():
                if self.tree.exists(node):
                    self.open_state[identifier] = bool(self.tree.item(node, "open"))
        self.tree.delete(*self.tree.get_children())
        self.group_nodes = {}
        self.entry_nodes = {}
        self.chain_nodes = {}
        self.resource_nodes = {}
        self.reference_nodes = {}
        selected_category = self.filter_ids.get(self.category_filter.get())
        if self.view_mode.get() == "按生产链":
            self.category_label.grid_remove()
            self.category_combo.grid_remove()
            self._refresh_chains()
            return
        self.category_label.grid()
        self.category_combo.grid()
        self.tree.heading("#0", text="游戏分类")
        self.tree.column("#0", width=145, minwidth=105)
        visible_count = 0
        for identifier in self._category_order():
            if selected_category is not None and identifier != selected_category:
                continue
            entries = self._ordered_entries(identifier)
            if not entries:
                continue
            node = f"group:{identifier}"
            values = self._subtotal(entries)
            self.tree.insert("", "end", iid=node, text=self.categories[identifier]["name"], values=values, open=self.open_state.get(identifier, True), tags=("group",))
            self.group_nodes[identifier] = node
            for offset, entry in enumerate(entries):
                child = f"entry:{entry['index']}"
                self.tree.insert(node, "end", iid=child, text="", values=[display(value) for value in entry["values"]], tags=("odd",) if offset % 2 else ())
                self.entry_nodes[child] = entry
                visible_count += 1
        self.visible_summary.set(f"显示 {visible_count} / {len(self.entries)} 条生产线")
        self.detail_note.set("当前分类没有生产行。" if not visible_count and self.entries else "各最终需求的生产链分别取整后加总；双击可查看完整明细。CSV 始终保留汇总和各链明细。")

    def _subtotal(self, entries):
        values = [""] * len(self.spec)
        values[0] = f"{len(entries)} 条生产线 · 小计"
        for key in ("rounded", "workers"):
            indexes = [index for index, column in enumerate(self.spec) if column[0] == key]
            if indexes:
                index = indexes[0]
                numbers = [entry["values"][index] for entry in entries]
                known = [number for number in numbers if isinstance(number, (int, float)) and math.isfinite(number)]
                values[index] = display(sum(known)) if len(known) == len(numbers) else f"{display(sum(known))}（部分未知）" if known else "未确认"
        return values

    def _chain_resource_name(self, identifier, chain):
        if identifier == chain.get("resource_id"):
            return chain.get("resource_name") or str(identifier)
        dataset = getattr(self.winfo_toplevel(), "dataset", None)
        if dataset is not None:
            label = dataset.label(identifier)
            if label != str(identifier):
                return label
        for entry in chain["entries"]:
            if entry.get("record", {}).get("resource_id") == identifier:
                return str(entry["values"][1])
        for item in chain.get("base_resources", []):
            if item.get("resource_id") == identifier and item.get("resource_name"):
                return str(item["resource_name"])
        return str(identifier)

    def _refresh_chains(self):
        """Render actual material dependencies, retaining one leaf per building row."""
        self.tree.heading("#0", text="最终物品 / 中间品")
        self.tree.column("#0", width=230, minwidth=145)
        visible_count = 0
        visible_chains = 0
        for chain in self.production_chains:
            ledger = chain["entries"]
            key = f"chain:{chain['index']}"
            values = self._subtotal(ledger)
            values[0] = f"需求 {display(chain.get('per_minute'))} / 分钟" if ledger else "无本地生产建筑 · 外部供给"
            if chain.get("ship_production_floor_per_minute", 0) > 0:
                values[0] = "造船配套 · 成品产业至少 1 座满产" if ledger else "造船配套 · 外部供给"
            label = chain.get("resource_name", chain.get("resource_id", "未命名物资"))
            self.tree.insert("", "end", iid=key, text=label, values=values, open=self.open_state.get(key, True), tags=("group",))
            self.group_nodes[key] = key
            self.chain_nodes[key] = chain
            visible_chains += 1
            producers = {}
            for entry in ledger:
                for resource in self._positive_resources(entry.get("record", {}), "outputs"):
                    producers.setdefault(resource, []).append(entry)
            emitted, products, active_resources = {}, {}, set()
            reference_count = 0

            def reference(parent, resource, target, *, cycle=False, building=False):
                nonlocal reference_count
                reference_count += 1
                node = f"{key}:reference:{reference_count}"
                prefix = "循环引用" if cycle else "建筑引用" if building else "共享中间品"
                title = f"{prefix}：{self._chain_resource_name(resource, chain)}"
                values = [""] * len(self.spec)
                values[0] = "已在本链列出 · 双击定位"
                self.tree.insert(parent, "end", iid=node, text=title, values=values, tags=("reference",))
                self.reference_nodes[node] = {"target": target, "resource_id": resource,
                                              "chain_id": chain.get("resource_id"), "cycle": cycle}

            def building_leaf(parent, entry):
                child = f"chain-entry:{entry['index']}"
                self.tree.insert(parent, "end", iid=child, text="", values=[display(value) for value in entry["values"]],
                                 tags=("odd",) if len(emitted) % 2 else ())
                self.entry_nodes[child] = entry
                emitted[entry["index"]] = child

            def product(parent, resource, *, root=False):
                if resource in products:
                    reference(parent, resource, products[resource], cycle=resource in active_resources)
                    return []
                node = key if root else f"{key}:resource:{resource}"
                products[resource] = node
                active_resources.add(resource)
                candidates = self._sort_entries(producers.get(resource, []))
                if not root:
                    values = [""] * len(self.spec)
                    values[0] = "中间品" if candidates else "基础物资 · 外部供给"
                    self.tree.insert(parent, "end", iid=node, text=self._chain_resource_name(resource, chain),
                                     values=values, open=self.open_state.get(node, True), tags=("resource",))
                    self.group_nodes[node] = node
                    self.resource_nodes[node] = {"resource_id": resource, "chain_id": chain.get("resource_id"),
                                                  "external": not candidates}
                branch_entries, inputs = [], set()
                for entry in candidates:
                    if entry["index"] in emitted:
                        reference(node, resource, emitted[entry["index"]], building=True)
                    else:
                        building_leaf(node, entry)
                        branch_entries.append(entry)
                        inputs.update(self._positive_resources(entry.get("record", {}), "inputs"))
                for item in sorted(inputs, key=lambda item: (self._chain_resource_name(item, chain), item)):
                    branch_entries.extend(product(node, item))
                active_resources.remove(resource)
                if not root:
                    values = self._subtotal(branch_entries)
                    values[0] = ("中间品 · 本分支已列建筑" if branch_entries else
                                 "由本链已列建筑供给" if candidates else "基础物资 · 外部供给")
                    self.tree.item(node, values=values)
                return branch_entries

            if ledger:
                product(key, chain.get("resource_id") or key, root=True)
            # Incomplete/legacy results can contain rows without a connected
            # final output. Keep them inspectable and exported exactly once.
            for entry in self._sort_entries(ledger):
                if entry["index"] in emitted:
                    continue
                outputs = self._positive_resources(entry.get("record", {}), "outputs")
                resource = entry.get("record", {}).get("resource_id")
                resource = resource if resource in outputs else next(iter(sorted(outputs)), None)
                if resource is not None and resource not in products:
                    product(key, resource)
                if entry["index"] not in emitted:
                    building_leaf(key, entry)
            visible_count += len(emitted)
        self.visible_summary.set(f"{visible_chains} 条产业链 · {visible_count} / {len(self.chain_entries)} 行")
        if not self.production_chains:
            note = "当前结果没有生产链明细，请重新计算。"
        else:
            note = "按最终物品展开中间品依赖；共享中间品和联产建筑只列一次，引用不重复计数。双击引用可定位；CSV 保留全部建筑明细。"
        self.detail_note.set(note)

    def set_expanded(self, expanded):
        for identifier in self.categories:
            self.open_state[identifier] = bool(expanded)
        for node in self.group_nodes.values():
            self.open_state[node] = bool(expanded)
            self.tree.item(node, open=bool(expanded))

    def sort_by(self, column):
        reverse = self.sort_state is not None and self.sort_state[0] == column and not self.sort_state[1]
        self.sort_state = (column, reverse)
        for key, title, _width in self.spec:
            self.tree.heading(key, text=title + (" ▼" if reverse else " ▲") if key == column else title)
        self.refresh()

    def export_rows(self):
        """The full leaf ledger, independent of the selected category or fold state."""
        rows = []
        for identifier in self._category_order():
            for entry in self._ordered_entries(identifier):
                rows.append((self.categories[identifier]["name"], *entry["values"]))
        return rows

    def export_chain_rows(self):
        rows = []
        for chain in self.production_chains:
            for identifier in self._category_order():
                for entry in self._ordered_entries(identifier, chain["entries"]):
                    rows.append((chain.get("resource_name", chain.get("resource_id")), chain.get("per_minute"), self.categories[identifier]["name"], *entry["values"]))
        return rows

    def export_chain_summaries(self):
        return [(chain.get("resource_name", chain.get("resource_id")), chain.get("per_minute"),
                 sum(item.get("count", 0) for item in chain.get("buildings", [])), chain.get("total_workers"),
                 chain.get("external_text", "—"), ("造船配套 · " if chain.get("ship_production_floor_per_minute", 0) > 0 else "")
                 + ("本地生产" if chain["entries"] else "无本地生产建筑 · 外部供给"))
                for chain in self.production_chains]

    def _selection_changed(self, _event=None):
        self._clear_relation_highlights()
        selected = self.tree.selection()
        if not selected:
            return
        entry = self.entry_nodes.get(selected[0])
        if entry:
            self._highlight_relations(selected[0])
            names = [str(category["name"]) for category in entry["categories"]]
            note = "主类别：" + names[0]
            if entry.get("chain"):
                chain = entry["chain"]
                note = "所属生产链：" + str(chain.get("resource_name", chain.get("resource_id"))) + "；" + note
            if len(names) > 1:
                note += "；其他菜单归属：" + "、".join(names[1:]) + "（本表仅在主类别计一次）"
            note += f"；当前视图直接原料来源 {len(self.related_nodes['upstream'])} 行、产品去向 {len(self.related_nodes['downstream'])} 行"
            if self.related_nodes["both"]:
                note += f"（其中 {len(self.related_nodes['both'])} 行互相供料，以浅蓝显示）"
            self.detail_note.set(note)
        elif selected[0] in self.chain_nodes:
            chain = self.chain_nodes[selected[0]]
            if chain.get("ship_production_floor_per_minute", 0) > 0:
                note = (f"造船配套：{chain.get('resource_name', chain.get('resource_id'))}；"
                        f"一次性造船用量 {display(chain['ship_construction_amount'])}；"
                        f"人口持续消费 {display(chain.get('consumption_per_minute', 0))} / 分钟。"
                        "成品产业按至少 1 座满产及其上游供料规划，一次性材料数量不作为每分钟消耗。")
            else:
                note = f"最终需求：{chain.get('resource_name', chain.get('resource_id'))} {display(chain.get('per_minute'))} / 分钟；外部供给：{chain.get('external_text', '—')}。"
            self.detail_note.set(note + ("此链没有本地生产建筑。" if not chain["entries"] else ""))
        elif selected[0] in self.reference_nodes:
            self.detail_note.set("此处引用本链已列出的供给，不增加建筑数；双击定位原节点。")
        elif selected[0] in self.resource_nodes:
            resource = self.resource_nodes[selected[0]]
            self.detail_note.set("该物资需要外部供给，没有虚构本地建筑。" if resource["external"] else
                                 "此节点按中间品展开原料依赖；建筑数只计本分支实际列出的建筑，引用不重复计数。")
        else:
            self.detail_note.set("类别小计只汇总本类别的建筑数，不合计不同物资的速率。")

    @staticmethod
    def _positive_resources(record, field):
        aliases = ("inputs_per_minute", "input_rates", "inputs") if field == "inputs" else ("outputs_per_minute", "output_rates", "outputs")
        amounts = first(record, *aliases, default={})
        if isinstance(amounts, list):
            amounts = {str(first(item, "resource_id", "resource", "item_id", "id", default="")):
                       first(item, "amount", "quantity", "per_minute", "rate_per_minute", default=None)
                       for item in amounts if isinstance(item, dict)}
        if not isinstance(amounts, dict):
            return set()
        return {str(resource) for resource, amount in amounts.items()
                if resource and isinstance(amount, (int, float)) and not isinstance(amount, bool)
                and math.isfinite(amount) and amount > 1e-8}

    @staticmethod
    def _recipe_key(entry):
        return first(entry.get("record", {}), "recipe_id", "building_id", "id", default=None)

    def _direct_relations(self, selected, candidate):
        selected_record, candidate_record = selected.get("record", {}), candidate.get("record", {})
        upstream = bool(self._positive_resources(selected_record, "inputs") & self._positive_resources(candidate_record, "outputs"))
        downstream = bool(self._positive_resources(selected_record, "outputs") & self._positive_resources(candidate_record, "inputs"))
        return upstream, downstream

    def _clear_relation_highlights(self):
        for node, tags in self.relation_base_tags.items():
            if self.tree.exists(node):
                self.tree.item(node, tags=tags)
        self.relation_base_tags = {}
        self.related_nodes = {"upstream": set(), "downstream": set(), "both": set()}

    def _highlight_relations(self, selected_node):
        """Mark direct material flows; aggregation never invents cross-chain edges."""
        self._clear_relation_highlights()
        selected = self.entry_nodes.get(selected_node)
        if selected is None:
            return
        upstream_keys, downstream_keys = set(), set()
        aggregated_chains = self.view_mode.get() != "按生产链" and bool(self.production_chains)
        if aggregated_chains:
            selected_key = self._recipe_key(selected)
            if selected_key is not None:
                for chain in self.production_chains:
                    for source in chain["entries"]:
                        if self._recipe_key(source) != selected_key:
                            continue
                        for candidate in chain["entries"]:
                            key = self._recipe_key(candidate)
                            if key is None or key == selected_key:
                                continue
                            upstream, downstream = self._direct_relations(source, candidate)
                            if upstream:
                                upstream_keys.add(key)
                            if downstream:
                                downstream_keys.add(key)
        for node, candidate in self.entry_nodes.items():
            if node == selected_node:
                continue
            if self.view_mode.get() == "按生产链" and candidate.get("chain_id") != selected.get("chain_id"):
                continue
            if aggregated_chains:
                key = self._recipe_key(candidate)
                upstream, downstream = key in upstream_keys, key in downstream_keys
            else:
                upstream, downstream = self._direct_relations(selected, candidate)
            if upstream:
                self.related_nodes["upstream"].add(node)
            if downstream:
                self.related_nodes["downstream"].add(node)
            if not upstream and not downstream:
                continue
            role = "both" if upstream and downstream else "upstream" if upstream else "downstream"
            if role == "both":
                self.related_nodes["both"].add(node)
            tags = tuple(self.tree.item(node, "tags"))
            self.relation_base_tags[node] = tags
            # Drop zebra striping temporarily so it cannot override relation colors.
            self.tree.item(node, tags=tuple(tag for tag in tags if tag != "odd") + ("relation_" + role,))

    def _open_detail(self, event):
        node = self.tree.identify_row(event.y)
        if node in self.reference_nodes:
            target = self.reference_nodes[node]["target"]
            self.tree.see(target)
            self.tree.selection_set(target)
            self.tree.focus(target)
            self._selection_changed()
            return "break"
        entry = self.entry_nodes.get(node)
        if entry and self.on_detail:
            self.on_detail(entry)
            return "break"
        return None

    def copy_selection(self, _event=None):
        rows = []
        for node in self.tree.selection():
            entry = self.entry_nodes.get(node)
            category = entry["categories"][0]["name"] if entry else self.tree.item(node, "text")
            rows.append("\t".join([str(category), *(str(value) for value in self.tree.item(node, "values"))]))
        if rows:
            self.clipboard_clear()
            self.clipboard_append("\n".join(rows))
        return "break"


class ProductionPathsDialog(tk.Toplevel):
    """Edit one route per resource in a private, cancel-safe working copy."""

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.dataset = app.dataset
        self.title("生产路径 / 替代品")
        width = max(900, min(1180, self.winfo_screenwidth() - 80))
        height = max(600, min(780, self.winfo_screenheight() - 100))
        self.geometry(f"{width}x{height}")
        self.minsize(900, 600)
        self.transient(app)
        self.working_choices = dict(app.recipe_choices)
        self.working_external = set(app.external_resources)
        self.working_supply_choices = dict(getattr(app, "supply_choices", {}))
        self.route_recommendations = {item["resource_id"]: dict(item) for item in getattr(app, "route_recommendations", [])}
        self.external_gaps = {
            str(first(row, "resource_id", "id", default=""))
            for row in (app.result or {}).get("base_resources", [])
            if isinstance(row, dict)
        }
        self.resources = {row_id(row): row for row in self.dataset.records["resources"]}
        self.recipes = {row_id(row): row for row in self.dataset.records["recipes"]}
        self.supply_routes = {row_id(row): row for row in record_list(self.dataset.raw.get("supply_routes", []))}
        self.supply_candidates: dict[str, list[dict]] = {}
        self.candidates: dict[str, list[dict]] = {}
        self.path_vars: dict[str, tk.BooleanVar] = {}
        self.path_buttons: dict[str, ttk.Checkbutton] = {}
        self.supply_vars: dict[str, tk.BooleanVar] = {}
        self.supply_buttons: dict[str, ttk.Checkbutton] = {}
        self.selected_resource_id: str | None = None
        self.wrapping_labels = []
        for recipe in self.recipes.values():
            if not recipe.get("enabled", True):
                continue
            for resource, amount in self._amounts(recipe.get("outputs")).items():
                if isinstance(amount, (int, float)) and math.isfinite(amount) and amount > 1e-8:
                    self.candidates.setdefault(resource, []).append(recipe)
        for candidates in self.candidates.values():
            candidates.sort(key=lambda recipe: (not recipe.get("is_default", False), row_id(recipe)))
        for route in self.supply_routes.values():
            for resource, amount in self._amounts(route.get("outputs")).items():
                if isinstance(amount, (int, float)) and math.isfinite(amount) and amount > 1e-8:
                    self.supply_candidates.setdefault(resource, []).append(route)

        container = ttk.Frame(self, padding=16)
        container.pack(fill="both", expand=True)
        ttk.Label(container, text="生产路径 / 替代品", style="Title.TLabel").pack(anchor="w")
        ttk.Label(container, text="每种物资选择一条生产或补给途径。科技解锁的手动补给单独列示，不视为持续生产；保存后统一生效。", style="Muted.TLabel", wraplength=1080).pack(anchor="w", pady=(5, 12))
        toolbar = ttk.Frame(container)
        toolbar.pack(fill="x", pady=(0, 10))
        ttk.Label(toolbar, text="查找物资、建筑或科技").pack(side="left")
        self.search = tk.StringVar()
        ttk.Entry(toolbar, textvariable=self.search).pack(side="left", fill="x", expand=True, padx=(10, 12))
        self.show_all = tk.BooleanVar(value=False)
        ttk.Checkbutton(toolbar, text="显示全部资源", variable=self.show_all, command=self.refresh_resources).pack(side="right")

        automatic = ttk.Frame(container)
        automatic.pack(fill="x", pady=(0, 8))
        self.auto_button = ttk.Button(automatic, text="按当前科技自动选择", command=self.auto_select)
        self.auto_button.pack(side="left")
        self.auto_message = tk.StringVar(value="本地自产优先；读取当前游戏科技可同步替代建筑的解锁状态。")
        ttk.Label(automatic, textvariable=self.auto_message, style="Muted.TLabel", wraplength=620).pack(
            side="left", fill="x", expand=True, padx=(12, 0))

        body = ttk.Frame(container)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1, minsize=260)
        body.columnconfigure(1, weight=2, minsize=450)
        body.rowconfigure(0, weight=1)
        left = ttk.Frame(body, padding=(0, 0, 12, 0))
        left.grid(row=0, column=0, sticky="nsew")
        self.resource_count = tk.StringVar()
        ttk.Label(left, textvariable=self.resource_count, style="Muted.TLabel", wraplength=300).pack(anchor="w", pady=(0, 8))
        self.resource_table = Table(left, [("resource", "物资", 120), ("routes", "来源数", 65), ("chosen", "当前设置", 140)], height=12)
        self.resource_table.pack(fill="both", expand=True)
        self.resource_table.tree.bind("<<TreeviewSelect>>", self._resource_selected)

        right = ttk.Frame(body)
        right.grid(row=0, column=1, sticky="nsew")
        self.resource_title = tk.StringVar(value="选择物资")
        ttk.Label(right, textvariable=self.resource_title, style="Subtitle.TLabel").pack(anchor="w")
        self.route_notice = tk.StringVar()
        self.notice_label = ttk.Label(right, textvariable=self.route_notice, style="Muted.TLabel", wraplength=600)
        self.notice_label.pack(anchor="w", fill="x", pady=(5, 8))
        self.external_var = tk.BooleanVar()
        self.external_check = ttk.Checkbutton(right, text="从外部供给这项物资", variable=self.external_var, command=self.toggle_external)
        self.external_check.pack(anchor="w")
        self.external_note = ttk.Label(right, text="", style="Muted.TLabel", wraplength=600)
        self.external_note.pack(anchor="w", fill="x", pady=(5, 8))
        ttk.Label(right, text="生产路径显示单座建筑基础值；手动补给显示每次投入和产出。", style="Muted.TLabel", wraplength=600).pack(anchor="w", pady=(0, 8))
        viewport = ttk.Frame(right)
        viewport.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(viewport, background="white", highlightthickness=1, highlightbackground=COLORS["line"])
        scroll = ttk.Scrollbar(viewport, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.path_body = ttk.Frame(self.canvas, style="Card.TFrame", padding=12)
        self.canvas_body_id = self.canvas.create_window((0, 0), window=self.path_body, anchor="nw")
        self.path_body.bind("<Configure>", lambda _event: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", self._resize_paths)
        self.bind("<MouseWheel>", self._mouse_wheel)

        footer = ttk.Frame(container, padding=(0, 12, 0, 0))
        footer.pack(side="bottom", fill="x", before=body)
        self.reset_button = ttk.Button(footer, text="恢复全部默认", command=self.reset_defaults)
        self.reset_button.pack(side="left")
        self.change_count = tk.StringVar()
        ttk.Label(footer, textvariable=self.change_count, style="Muted.TLabel").pack(side="left", padx=12)
        self.save_button = ttk.Button(footer, text="保存路径设置", command=self.save, style="Accent.TButton")
        self.save_button.pack(side="right")
        self.cancel_button = ttk.Button(footer, text="取消", command=self.destroy)
        self.cancel_button.pack(side="right", padx=10)
        self.search.trace_add("write", lambda *_args: self.refresh_resources())
        self.refresh_resources()
        self.grab_set()

    @staticmethod
    def _amounts(value):
        if isinstance(value, dict):
            return value
        if isinstance(value, list):
            return {str(first(item, "resource_id", "resource", "item_id", "id", default="")): first(item, "amount", "quantity", "count", default=None) for item in value if isinstance(item, dict)}
        return {}

    def route_name(self, recipe):
        building_id = recipe.get("building_id")
        building = self.dataset.by_id.get(str(building_id))
        text = named(building) if building else named(recipe)
        if text.startswith("/Game/") or text == row_id(recipe):
            text = str(first(recipe, "name_en", "name", default="未命名建筑")).rsplit("/", 1)[-1]
        return text

    def default_recipe_id(self, resource):
        recipes = self.candidates.get(resource, [])
        return row_id(recipes[0]) if recipes else None

    def chosen_recipe_id(self, resource):
        if resource in self.working_choices:
            return self.working_choices[resource]
        return self.default_recipe_id(resource)

    def _row_values(self, resource):
        candidates = self.candidates.get(resource, [])
        chosen = self.chosen_recipe_id(resource)
        supply_id = self.working_supply_choices.get(resource)
        if resource in self.working_external:
            state = "外部供给 · 路径暂停"
        elif supply_id in {row_id(route) for route in self.supply_candidates.get(resource, [])}:
            state = "手动补给 · " + named(self.supply_routes[supply_id])
        elif supply_id:
            state = "原补给途径已不可用"
        elif chosen in {row_id(recipe) for recipe in candidates}:
            state = self.route_name(self.recipes[chosen])
            if resource not in self.working_choices:
                state = "默认 · " + state
        elif resource in self.working_choices:
            state = "原路径已不可用"
        else:
            state = "无本地生产路径"
        recommendation = self.route_recommendations.get(resource)
        if recommendation and not (resource in self.working_external) and recommendation.get("route_id") in (chosen, supply_id):
            state += " · 科技自动"
        return named(self.resources[resource]), len(candidates) + len(self.supply_candidates.get(resource, [])), state

    def _featured_resource(self, resource):
        return (len(self.candidates.get(resource, [])) > 1
                or bool(self.supply_candidates.get(resource))
                or resource in self.working_external
                or resource in self.working_choices
                or resource in self.working_supply_choices
                or resource in self.external_gaps)

    def _related_technologies(self, recipe):
        related = []
        for technology in self.dataset.records["technologies"]:
            for level in technology.get("levels", []):
                if any(any(target in ("*", row_id(recipe), recipe.get("building_id"))
                           for target in (effect.get("recipe_ids") or effect.get("target_ids")
                                          or effect.get("building_ids") or [effect.get("target_id")])
                           if target is not None)
                       for effect in level.get("effects", [])):
                    related.append(technology)
                    break
        return related

    def refresh_resources(self):
        needle = self.search.get().strip().casefold()
        previous = self.selected_resource_id
        visible = []
        for resource, record in self.resources.items():
            if not self.show_all.get() and not needle and not self._featured_resource(resource):
                continue
            routes = self.candidates.get(resource, [])
            technology_names = [named(technology) for recipe in routes
                                for technology in self._related_technologies(recipe)]
            supply_text = [" ".join([named(route), self.dataset.label(route.get("building_id", ""))]
                                     + [str(location.get("category_name", ""))
                                        for location in route.get("compass_locations", [])])
                           for route in self.supply_candidates.get(resource, [])]
            haystack = " ".join([named(record), str(record.get("name_en", "")), resource]
                                + [self.route_name(recipe) for recipe in routes]
                                + technology_names + supply_text).casefold()
            if needle and not all(part in haystack for part in needle.split()):
                continue
            visible.append(resource)
        self.resource_table.populate([self._row_values(resource) for resource in visible], visible)
        mode = "全部资源" if self.show_all.get() or needle else "替代路径与外部供给"
        self.resource_count.set(f"{mode} · 显示 {len(visible)} 项")
        if visible:
            selected = previous if previous in visible else visible[0]
            self.resource_table.tree.selection_set(selected)
            self.resource_table.tree.see(selected)
        self._resource_selected()
        self._refresh_change_count()

    def _refresh_change_count(self):
        self.change_count.set(f"路径 {len(self.working_choices)} · 手动补给 {len(self.working_supply_choices)} · 外部供给 {len(self.working_external)}")

    def _resource_selected(self, _event=None):
        selected = self.resource_table.tree.selection()
        self.selected_resource_id = selected[0] if selected else None
        for child in self.path_body.winfo_children():
            child.destroy()
        self.path_vars = {}
        self.path_buttons = {}
        self.supply_vars = {}
        self.supply_buttons = {}
        self.wrapping_labels = []
        self.canvas.yview_moveto(0)
        resource = self.selected_resource_id
        if resource is None:
            self.resource_title.set("没有匹配的物资")
            self.route_notice.set("尝试清空关键词，或勾选“显示全部资源”。")
            self.external_var.set(False)
            self.external_check.configure(state="disabled")
            self.external_note.configure(text="")
            return
        self.external_check.configure(state="normal")
        self.resource_title.set(named(self.resources[resource]))
        external = resource in self.working_external
        self.external_var.set(external)
        self.external_note.configure(text="外部供给已启用：暂停所选生产或补给途径。原选择保留，关闭外部供给后恢复。" if external else "外部供给关闭：使用下方选择；未选择可用来源时，仍列出需要外部补充的数量。")
        default = self.default_recipe_id(resource)
        chosen = self.chosen_recipe_id(resource)
        candidates = self.candidates.get(resource, [])
        supply_candidates = self.supply_candidates.get(resource, [])
        chosen_supply = self.working_supply_choices.get(resource)
        if default:
            notice = "默认路线：" + self.route_name(self.recipes[default])
            if chosen not in {row_id(recipe) for recipe in candidates}:
                notice += "。已保存的路径不在当前数据中，请重新选择。"
            self.route_notice.set(notice)
        else:
            self.route_notice.set("没有连续生产路径。下列为科技解锁的手动补给途径。" if supply_candidates else "当前游戏数据没有可用于生产此物资的本地路径。")
            if not supply_candidates:
                ttk.Label(self.path_body, text="计算时会列出持续需要外部补充的数量。", style="Card.TLabel", wraplength=480).pack(anchor="w", pady=15)
        recommendation = self.route_recommendations.get(resource)
        if recommendation and recommendation.get("reason"):
            self.route_notice.set(self.route_notice.get() + "。自动选择依据：" + recommendation["reason"])
        for index, recipe in enumerate(candidates):
            identifier = row_id(recipe)
            card = ttk.Frame(self.path_body, style="Card.TFrame", padding=(4, 8))
            card.pack(fill="x", pady=(0, 8))
            variable = tk.BooleanVar(value=identifier == chosen and not chosen_supply)
            self.path_vars[identifier] = variable
            title = self.route_name(recipe) + ("  ·  默认路线" if identifier == default else "")
            check = ttk.Checkbutton(card, text=title, variable=variable, command=lambda key=identifier: self.select_path(key))
            check.pack(anchor="w", fill="x")
            if external:
                check.configure(state="disabled")
            self.path_buttons[identifier] = check
            details = self._path_details(recipe, resource)
            for text in details:
                label = ttk.Label(card, text=text, style="Card.TLabel", wraplength=600)
                label.pack(anchor="w", fill="x", pady=(5, 0), padx=(24, 4))
                self.wrapping_labels.append(label)
            if index < len(candidates) - 1:
                ttk.Separator(self.path_body).pack(fill="x", pady=(0, 4))
        if supply_candidates:
            ttk.Label(self.path_body, text="科技解锁的手动补给", style="Subtitle.TLabel").pack(anchor="w", pady=(8, 4))
            for route in supply_candidates:
                identifier = row_id(route)
                card = ttk.Frame(self.path_body, style="Card.TFrame", padding=(4, 8))
                card.pack(fill="x", pady=(0, 8))
                variable = tk.BooleanVar(value=identifier == chosen_supply)
                self.supply_vars[identifier] = variable
                check = ttk.Checkbutton(card, text=named(route), variable=variable,
                                        command=lambda key=identifier: self.select_supply(key))
                check.pack(anchor="w", fill="x")
                if external or not self._supply_selectable(route):
                    check.configure(state="disabled")
                self.supply_buttons[identifier] = check
                for text in self._supply_details(route):
                    label = ttk.Label(card, text=text, style="Card.TLabel", wraplength=600)
                    label.pack(anchor="w", fill="x", pady=(5, 0), padx=(24, 4))
                    self.wrapping_labels.append(label)
        self._resize_paths()

    @staticmethod
    def _supply_selectable(route):
        cooldown = route.get("cooldown_seconds")
        return (route.get("repeatable") is True
                and route.get("selectable", True) is not False
                and isinstance(cooldown, (int, float)) and not isinstance(cooldown, bool)
                and math.isfinite(cooldown) and cooldown >= 0
                and isinstance(route.get("inputs"), dict)
                and isinstance(route.get("outputs"), dict)
                and bool(route["outputs"]))

    def _supply_details(self, route):
        locations = []
        for location in route.get("compass_locations", []):
            category, ring = location.get("category_name"), location.get("ring")
            if category and ring:
                locations.append(f"{category} · 第 {ring} 环")
        building = self.dataset.label(route.get("building_id", ""))
        details = ["解锁建筑：" + building + ("（" + "、".join(locations) + "）" if locations else "")]
        inputs, outputs = route.get("inputs"), route.get("outputs")
        details.append("每次投入：" + (self.dataset.pairs_text(inputs) if inputs else "无物资投入" if inputs == {} else "尚未确认"))
        details.append("每次获得：" + (self.dataset.pairs_text(outputs) if outputs else "尚未确认"))
        cooldown = route.get("cooldown_seconds")
        if (isinstance(cooldown, (int, float)) and not isinstance(cooldown, bool)
                and math.isfinite(cooldown) and cooldown >= 0):
            details.append(f"事件配置冷却：{display(cooldown)} 游戏秒。"
                           + ("" if route.get("repeatable") is True else "此数值不能证明可反复兑换。"))
        else:
            details.append("冷却：未确认；不推算持续产能或建筑数量。")
        group = route.get("cooldown_group_id")
        shared = [candidate for candidate in self.supply_routes.values()
                  if group and candidate.get("cooldown_group_id") == group]
        if len(shared) > 1:
            goods = dict.fromkeys(key for candidate in shared for key in (candidate.get("outputs") or {}))
            details.append("共享冷却：" + "、".join(self.dataset.label(key) for key in goods)
                           + "属于同一事件，每次只能选择一项补给。")
        if self._supply_selectable(route):
            details.append("需手动操作。勾选表示已具备解锁条件；计算所需操作次数和投入，不视为自动工厂。")
        elif route.get("repeatable") is False:
            details.append("一次性获取：不能维持持续供给，仅作来源参考。")
        else:
            details.append("重复获取条件、冷却或完整成本尚未确认，仅作来源参考，不能用于持续供给计算。")
        if route.get("note"):
            details.append(str(route["note"]))
        return details

    def _path_details(self, recipe, resource):
        cycle = recipe.get("cycle_seconds")
        factor = 60 / cycle if isinstance(cycle, (int, float)) and math.isfinite(cycle) and cycle > 0 else None
        def rates(field):
            items = self._amounts(recipe.get(field))
            if factor is None or any(not isinstance(value, (int, float)) or not math.isfinite(value) for value in items.values()):
                return None
            return {key: amount * factor for key, amount in items.items()}
        outputs, inputs = rates("outputs"), rates("inputs")
        output = outputs.get(resource) if outputs is not None else None
        details = [f"基础产出：{self.dataset.label(resource)} {display(output)} / 游戏分钟"]
        unlocked = getattr(self.app, "unlocked_buildings", None)
        if unlocked is not None:
            details.append("当前游戏：已解锁并可用" if recipe.get("building_id") in unlocked
                           else "当前游戏：尚未解锁或不可用，可手动选择用于规划")
        coproducts = {key: value for key, value in (outputs or {}).items() if key != resource}
        if coproducts:
            details.append("同时产出：" + self.dataset.pairs_text(coproducts) + " / 游戏分钟")
        details.append("原料：" + (self.dataset.pairs_text(inputs) + " / 游戏分钟" if inputs else "无物料投入" if inputs is not None else "速率尚未确认"))
        workers = recipe.get("workers")
        details.append("工人：" + (self.dataset.pairs_text(workers) if workers else "0 人" if workers is not None else "人数尚未确认"))
        affected = []
        for technology in self._related_technologies(recipe):
            level = self.app.tech_levels.get(row_id(technology), 0)
            affected.append(f"{named(technology)}（{level} 级）" if level else f"{named(technology)}（未选）")
        details.append("相关科技：" + "、".join(affected) if affected else "相关科技：当前数据未列出直接影响此建筑的科技。")
        return details

    def select_path(self, recipe_id):
        resource = self.selected_resource_id
        if resource is None or recipe_id not in self.path_vars:
            return
        if resource in self.working_external:
            return
        self.route_recommendations.pop(resource, None)
        self.working_supply_choices.pop(resource, None)
        if recipe_id == self.default_recipe_id(resource):
            self.working_choices.pop(resource, None)
        else:
            self.working_choices[resource] = recipe_id
        # Clicking the selected box keeps it selected: one path is always active.
        for identifier, variable in self.path_vars.items():
            variable.set(identifier == recipe_id)
        for variable in self.supply_vars.values():
            variable.set(False)
        self._update_selected_row()

    def select_supply(self, route_id):
        resource = self.selected_resource_id
        route = self.supply_routes.get(route_id)
        if (resource is None or route_id not in self.supply_vars or resource in self.working_external
                or route is None or not self._supply_selectable(route)):
            return
        # A manual source can be unchecked to return to unspecified external supply.
        self.route_recommendations.pop(resource, None)
        if self.supply_vars[route_id].get():
            self.working_supply_choices[resource] = route_id
        else:
            self.working_supply_choices.pop(resource, None)
        self._update_selected_row()
        self._resource_selected()

    def toggle_external(self):
        resource = self.selected_resource_id
        if resource is None:
            return
        self.route_recommendations.pop(resource, None)
        if self.external_var.get():
            self.working_external.add(resource)
        else:
            self.working_external.discard(resource)
        self._update_selected_row()
        self._resource_selected()

    def _update_selected_row(self):
        resource = self.selected_resource_id
        if resource and self.resource_table.tree.exists(resource):
            self.resource_table.tree.item(resource, values=self._row_values(resource))
        self._refresh_change_count()

    def _resize_paths(self, event=None):
        width = event.width if event is not None else self.canvas.winfo_width()
        self.canvas.itemconfigure(self.canvas_body_id, width=max(100, width))
        for label in self.wrapping_labels:
            label.configure(wraplength=max(180, width - 72))
        self.notice_label.configure(wraplength=max(180, width))
        self.external_note.configure(wraplength=max(180, width))

    def _mouse_wheel(self, event):
        if event.widget == self.canvas or str(event.widget).startswith(str(self.path_body)):
            self.canvas.yview_scroll(-int(event.delta / 120), "units")
            return "break"
        return None

    def reset_defaults(self):
        self.working_choices.clear()
        self.working_external.clear()
        self.working_supply_choices.clear()
        self.route_recommendations.clear()
        self.refresh_resources()

    def auto_select(self):
        from production_routes import apply_production_preferences
        try:
            proposal = apply_production_preferences(self.dataset.raw, {
                "recipe_choices": dict(self.working_choices),
                "external_resources": sorted(self.working_external),
                "supply_choices": dict(self.working_supply_choices),
                "tech_levels": dict(self.app.tech_levels),
                "unlocked_buildings": None if self.app.unlocked_buildings is None else sorted(self.app.unlocked_buildings),
            })
        except (ValueError, TypeError) as error:
            messagebox.showerror("无法自动选择", str(error), parent=self)
            return
        self.working_choices = dict(proposal["recipe_choices"])
        self.working_external = set(proposal["external_resources"])
        self.working_supply_choices = dict(proposal["supply_choices"])
        self.route_recommendations = {item["resource_id"]: item for item in proposal.get("recommendations", [])}
        self.auto_message.set("；".join(proposal.get("warnings", [])) or
                             f"已按当前科技调整 {len(proposal.get('changes', []))} 项来源；保存路径设置后生效，可继续手动修改。")
        self.refresh_resources()

    def save(self):
        self.app.recipe_choices = dict(self.working_choices)
        self.app.external_resources = set(self.working_external)
        self.app.supply_choices = dict(self.working_supply_choices)
        self.app.route_recommendations = list(self.route_recommendations.values())
        self.app._mark_result_stale()
        self.app.status.set("生产路径设置已保存；请重新计算应用到产业方案。")
        self.destroy()


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"{APP_NAME} {APP_VERSION}")
        width = max(1080, min(1440, self.winfo_screenwidth() - 70))
        height = max(720, min(940, self.winfo_screenheight() - 90))
        self.geometry(f"{width}x{height}")
        self.minsize(1080, 720)
        self.configure(background=COLORS["bg"])
        self.dataset = Dataset()
        self.fleet: dict[str, int] = {}
        self.recipe_choices: dict[str, str] = {}
        self.external_resources: set[str] = set()
        self.supply_choices: dict[str, str] = {}
        self.tech_levels: dict[str, int] = {}
        self.unlocked_buildings: set[str] | None = None
        self.route_recommendations: list[dict] = []
        self.result: dict | None = None
        self.result_fleet: dict[str, int] = {}
        self.result_options: dict = {}
        self.result_scope = "整个舰队"
        self.result_summary_base = ""
        self.result_is_stale = False
        self.result_data_meta: dict = {}
        self.export_tables: list[tuple[str, list[str], list[tuple]]] = []
        self.event_queue: queue.Queue = queue.Queue()
        self.busy = False
        self.busy_kind = ""
        self.edit_widget = None
        self.settings = {}
        self.category = "resources"
        self.reference_rows: dict[str, dict] = {}
        self.ship_rows: dict[str, dict] = {}
        self.error_at_start = None
        self.loaded_cache_path = CACHE_PATH
        self._style()
        try:
            self.settings = read_json(SETTINGS_PATH, {}) or {}
            if not isinstance(self.settings, dict):
                raise ValueError("设置文件应为 JSON 对象。")
        except (OSError, ValueError) as error:
            self.settings = {}
            self.error_at_start = f"上次设置无法读取，已使用默认设置。\n{error}"
        self._build_shell()
        self._build_overview()
        self._build_reference()
        self._build_calculator()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.after(80, self._load_cache)
        self.after(150, self._drain_queue)

    def _style(self):
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(".", font=(FONT, 10), background=COLORS["bg"], foreground=COLORS["ink"])
        style.configure("TFrame", background=COLORS["bg"])
        style.configure("Card.TFrame", background=COLORS["surface"])
        style.configure("TLabel", background=COLORS["bg"])
        style.configure("Muted.TLabel", foreground=COLORS["muted"])
        style.configure("Title.TLabel", font=(FONT, 21, "bold"))
        style.configure("Subtitle.TLabel", font=(FONT, 13, "bold"))
        style.configure("Card.TLabel", background=COLORS["surface"])
        style.configure("Metric.TLabel", background=COLORS["surface"], font=(FONT, 25, "bold"), foreground=COLORS["accent"])
        style.configure("TButton", padding=(14, 8))
        style.configure("Compact.TButton", padding=(10, 3))
        style.configure("Accent.TButton", background=COLORS["accent"], foreground="white", font=(FONT, 10, "bold"))
        style.configure("Compact.Accent.TButton", padding=(10, 3))
        style.map("Accent.TButton", background=[("active", "#205a70"), ("disabled", "#9aaab5")])
        style.configure("Treeview", background="white", fieldbackground="white", rowheight=31, borderwidth=0)
        style.configure("Treeview.Heading", background="#e5edf3", foreground=COLORS["ink"], font=(FONT, 10, "bold"), padding=(8, 9))
        style.configure("Fleet.Treeview", rowheight=25)
        style.configure("Fleet.Treeview.Heading", padding=(4, 4))
        style.configure("Production.Treeview", rowheight=25)
        style.configure("Production.Treeview.Heading", padding=(8, 3))
        style.map("Treeview", background=[("selected", "#d4e9f3")], foreground=[("selected", COLORS["ink"])])
        style.configure("TNotebook", borderwidth=0, background=COLORS["bg"])
        style.configure("TNotebook.Tab", padding=(22, 11))
        style.layout("Results.TNotebook.Tab", [])
        style.map("TNotebook.Tab", background=[("selected", "white")], foreground=[("selected", COLORS["accent"])])
        style.configure("TLabelframe", bordercolor=COLORS["line"])
        style.configure("TLabelframe.Label", font=(FONT, 10, "bold"))

    def _build_shell(self):
        banner = tk.Frame(self, background=COLORS["nav"], padx=25, pady=17)
        banner.pack(fill="x")
        tk.Label(banner, text="纵横密湾", font=(FONT, 23, "bold"), foreground="white", background=COLORS["nav"]).pack(side="left")
        tk.Label(banner, text="舰队与产业图鉴", font=(FONT, 14), foreground="#bdd8e5", background=COLORS["nav"], padx=20).pack(side="left")
        tk.Label(banner, text="离线查询  /  舰队供给  /  产业配比", font=(FONT, 10), foreground="#bdd8e5", background=COLORS["nav"]).pack(side="right")
        toolbar = ttk.Frame(self, padding=(22, 12))
        toolbar.pack(fill="x")
        self.source_label = ttk.Label(toolbar, text="尚未载入游戏数据", style="Muted.TLabel")
        self.source_label.pack(side="left", fill="x", expand=True)
        self.import_button = ttk.Button(toolbar, text="读取游戏目录 / 更新数据", command=self._choose_import, style="Accent.TButton")
        self.import_button.pack(side="right")
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=22, pady=(0, 10))
        self.overview = ttk.Frame(self.notebook, padding=20)
        self.reference = ttk.Frame(self.notebook, padding=14)
        self.calculator = ttk.Frame(self.notebook, padding=14)
        self.notebook.add(self.overview, text="概览与数据")
        self.notebook.add(self.reference, text="资源 · 产业 · 海盗 · 船只")
        self.notebook.add(self.calculator, text="舰队供给计算器")
        footer = ttk.Frame(self, padding=(24, 5, 24, 12))
        footer.pack(fill="x")
        self.status = tk.StringVar(value="准备就绪")
        ttk.Label(footer, textvariable=self.status, style="Muted.TLabel").pack(side="left", fill="x", expand=True)
        self.progress = ttk.Progressbar(footer, mode="indeterminate", length=180)
        ttk.Label(footer, text=f"离线版 {APP_VERSION}", style="Muted.TLabel").pack(side="right")

    def _build_overview(self):
        ttk.Label(self.overview, text="从游戏数据，到你的舰队", style="Title.TLabel").pack(anchor="w")
        ttk.Label(self.overview, text="查询完整条目，按最高等级船员满员计算舰队消耗，并逐层展开生产链。", style="Muted.TLabel").pack(anchor="w", pady=(6, 22))
        metrics = ttk.Frame(self.overview)
        metrics.pack(fill="x")
        self.metric_values = {}
        for index, (key, label, _aliases) in enumerate(Dataset.CATEGORIES):
            card = ttk.Frame(metrics, style="Card.TFrame", padding=(18, 16))
            card.grid(row=0, column=index, padx=(0, 12) if index < len(Dataset.CATEGORIES) - 1 else 0, sticky="nsew")
            metrics.columnconfigure(index, weight=1)
            variable = tk.StringVar(value="—")
            self.metric_values[key] = variable
            ttk.Label(card, textvariable=variable, style="Metric.TLabel").pack(anchor="w")
            ttk.Label(card, text=label, style="Card.TLabel").pack(anchor="w", pady=(5, 0))
        body = ttk.Panedwindow(self.overview, orient="horizontal")
        body.pack(fill="both", expand=True, pady=(20, 0))
        left = ttk.Labelframe(body, text="数据版本与来源", padding=16)
        right = ttk.Labelframe(body, text="使用与计算口径", padding=16)
        body.add(left, weight=3)
        body.add(right, weight=2)
        self.metadata_text = self._text(left, height=15)
        self._set_text(self.metadata_text, "尚无数据缓存。\n\n点击右上角“读取游戏目录 / 更新数据”，选择包含 CorsairCove.exe 的游戏安装目录。\n\n首次读取完成后，查询与计算均可离线使用。")
        self.notes_text = self._text(right, height=15)
        self._set_text(self.notes_text,
            "1  建立舰队\n在计算器中填写每种船的数量。船员等级和满员人数来自游戏数据。\n\n"
            "2  查看供给与产业\n物资需求按统一时间单位展示。理论建筑数用于观察产业比例，向上取整数用于实际规划。\n\n"
            "3  调整生产假设\n可设置统一生产效率、建筑科技等级、生产配方，以及从库存或其他岛屿供给的资源。\n\n"
            "4  游戏更新后重新读取\n程序保留一份本地数据缓存。读取失败不会覆盖旧缓存；如游戏改变数据格式，会显示具体错误。\n\n"
            "范围说明\n计算结果以读取到的规则和已列明假设为准。运输、岛屿摆放、缺工、特殊加成等若未建模，不视为已覆盖。")
        actions = ttk.Frame(self.overview)
        actions.pack(fill="x", pady=(16, 0))
        ttk.Button(actions, text="开始配置舰队", command=lambda: self.notebook.select(self.calculator), style="Accent.TButton").pack(side="left")
        ttk.Button(actions, text="打开数据文件夹", command=self._open_data_dir).pack(side="left", padx=10)
        ttk.Button(actions, text="查看完整数据 JSON", command=self._show_dataset_raw).pack(side="left")

    def _build_reference(self):
        controls = ttk.Frame(self.reference)
        controls.pack(fill="x", pady=(0, 12))
        ttk.Label(controls, text="查找条目", style="Subtitle.TLabel").pack(side="left")
        self.search = tk.StringVar()
        entry = ttk.Entry(controls, textvariable=self.search, width=45)
        entry.pack(side="left", padx=(16, 10), fill="x", expand=True)
        ttk.Label(controls, text="中文名、英文名、编号、原始字段", style="Muted.TLabel").pack(side="left")
        ttk.Button(controls, text="清空", command=lambda: self.search.set("")).pack(side="left", padx=(10, 0))
        self.search.trace_add("write", lambda *_: self._refresh_reference())
        panel = ttk.Panedwindow(self.reference, orient="horizontal")
        panel.pack(fill="both", expand=True)
        categories = ttk.Frame(panel, padding=(0, 0, 10, 0), width=180)
        panel.add(categories, weight=0)
        self.category_list = tk.Listbox(categories, font=(FONT, 11), width=19, background="white", foreground=COLORS["ink"], borderwidth=0, highlightthickness=0, activestyle="none", selectbackground="#d4e9f3", selectforeground=COLORS["ink"], exportselection=False)
        self.category_list.pack(fill="both", expand=True)
        self.category_list.bind("<<ListboxSelect>>", self._select_category)
        self._refresh_category_labels()
        self.category_list.selection_set(0)
        listing = ttk.Frame(panel)
        panel.add(listing, weight=4)
        self.reference_count = ttk.Label(listing, text="0 个条目", style="Muted.TLabel")
        self.reference_count.pack(anchor="w", pady=(0, 8))
        self.reference_table = Table(listing, [("name", "名称", 190), ("kind", "分类 / 等级", 135), ("brief", "关键数据", 260)])
        self.reference_table.pack(fill="both", expand=True)
        self.reference_table.tree.bind("<<TreeviewSelect>>", self._select_reference)
        self.reference_table.tree.bind("<Double-1>", lambda _event: self._open_selected_detail())
        detail = ttk.Frame(panel, padding=(12, 0, 0, 0))
        panel.add(detail, weight=3)
        self.detail_title = ttk.Label(detail, text="选择条目查看详情", style="Subtitle.TLabel", wraplength=380)
        self.detail_title.pack(anchor="w", pady=(0, 10))
        detail_notebook = ttk.Notebook(detail)
        detail_notebook.pack(fill="both", expand=True)
        friendly = ttk.Frame(detail_notebook, padding=10)
        raw = ttk.Frame(detail_notebook, padding=10)
        detail_notebook.add(friendly, text="条目详情")
        detail_notebook.add(raw, text="原始字段")
        self.detail_text = self._text(friendly)
        self.raw_text = self._text(raw, mono=True)
        self._set_text(self.detail_text, "左侧选择类别，再用关键词查找。\n\n双击条目可在独立窗口查看详情；选中表格后按 Ctrl+C 可复制。")

    def _build_calculator(self):
        from fleet_ui import FleetGroupedTable

        top = ttk.Frame(self.calculator)
        top.pack(fill="x", pady=(0, 8))
        ttk.Label(top, text="配置舰队", style="Subtitle.TLabel").pack(side="left")
        ttk.Label(top, text="最高等级船员 · 全员满编", style="Muted.TLabel").pack(side="left", padx=16)
        self.show_other_ships = tk.BooleanVar(value=False)
        ttk.Checkbutton(top, text="显示其他舰船", variable=self.show_other_ships, command=self._refresh_ships).pack(side="left")
        ttk.Button(top, text="载入舰队", command=self._load_fleet, style="Compact.TButton").pack(side="right")
        ttk.Button(top, text="保存舰队", command=self._save_fleet, style="Compact.TButton").pack(side="right", padx=8)
        paned = ttk.Panedwindow(self.calculator, orient="horizontal")
        paned.pack(fill="both", expand=True)
        self.calculator_paned = paned
        self._calculator_split_initialized = False
        paned.bind("<Configure>", self._resize_calculator_split)
        inputs = ttk.Frame(paned, padding=(0, 0, 9, 0))
        paned.add(inputs, weight=0)
        inputs.rowconfigure(0, weight=1)
        inputs.columnconfigure(0, weight=1)
        self.ship_table = FleetGroupedTable(inputs)
        self.ship_table.grid(row=0, column=0, sticky="nsew")
        self.ship_table.tree.bind("<Double-1>", self._edit_ship_count)
        self.ship_table.tree.bind("<Return>", self._edit_ship_count)
        self.ship_table.tree.bind("<<TreeviewSelect>>", self._ship_selected, add="+")
        settings = ttk.Frame(inputs, padding=(0, 5, 0, 5))
        settings.grid(row=1, column=0, sticky="ew")
        ttk.Label(settings, text="选中数量").pack(side="left")
        self.quantity = tk.StringVar(value="0")
        self.quantity_entry = ttk.Spinbox(settings, from_=0, to=1000000, increment=1, textvariable=self.quantity, width=7)
        self.quantity_entry.pack(side="left", padx=6)
        self.quantity_entry.bind("<Return>", lambda _event: self._apply_quantity())
        ttk.Button(settings, text="应用", command=self._apply_quantity, style="Compact.TButton").pack(side="left")
        ttk.Button(settings, text="全部归零", command=self._zero_fleet, style="Compact.TButton").pack(side="right")
        assumptions = ttk.Frame(inputs, padding=(0, 0, 0, 5))
        assumptions.grid(row=2, column=0, sticky="ew")
        ttk.Label(assumptions, text="效率 %").grid(row=0, column=0, sticky="w")
        self.efficiency = tk.StringVar(value="100")
        self.efficiency_entry = ttk.Entry(assumptions, textvariable=self.efficiency, width=6)
        self.efficiency_entry.grid(row=0, column=1, padx=(5, 10), sticky="w")
        self.efficiency.trace_add("write", lambda *_: self._mark_result_stale())
        ttk.Label(assumptions, text="范围").grid(row=0, column=2, sticky="w")
        self.calculation_scope = tk.StringVar(value="整个舰队")
        self.scope_box = ttk.Combobox(assumptions, textvariable=self.calculation_scope, values=("整个舰队", "选中船型：单艘", "选中船型：全部数量"), state="readonly", width=16)
        self.scope_box.grid(row=0, column=3, padx=(5, 0), sticky="ew")
        assumptions.columnconfigure(3, weight=1)
        self.calculation_scope.trace_add("write", lambda *_: self._mark_result_stale())
        self.include_ship_production = tk.BooleanVar(value=True)
        self.ship_production_check = ttk.Checkbutton(
            assumptions, text="计入造船配套（成品产业至少1座满产）", variable=self.include_ship_production)
        self.ship_production_check.grid(row=1, column=0, columnspan=4, sticky="w", pady=(5, 0))
        self.include_ship_production.trace_add("write", lambda *_: self._mark_result_stale())
        advanced = ttk.Frame(inputs, padding=(0, 0, 0, 5))
        advanced.grid(row=3, column=0, sticky="ew")
        self.production_button = ttk.Button(advanced, text="生产路径 / 替代品", command=self._production_options, style="Compact.Accent.TButton")
        self.production_button.pack(side="left")
        self.tech_button = ttk.Button(advanced, text="建筑科技（未选）", command=self._technology_options, style="Compact.TButton")
        self.tech_button.pack(side="right")
        calculate = ttk.Frame(inputs)
        calculate.grid(row=4, column=0, sticky="ew")
        self.calculate_button = ttk.Button(calculate, text="计算舰队供给", command=self._calculate, style="Compact.Accent.TButton")
        self.calculate_button.pack(fill="x")
        output = ttk.Frame(paned, padding=(9, 0, 0, 0))
        paned.add(output, weight=1)
        output.rowconfigure(2, weight=1)
        output.columnconfigure(0, weight=1)
        self.result_summary = tk.StringVar(value="填写舰船数量后开始计算。没有数据时，请先读取游戏目录。")
        self.result_summary_label = ttk.Label(output, textvariable=self.result_summary, font=(FONT, 11, "bold"), wraplength=520)
        self.result_summary_label.grid(row=0, column=0, sticky="ew", pady=(3, 5))
        output.bind("<Configure>", lambda event: self.result_summary_label.configure(wraplength=max(250, event.width - 25)))
        navigation = ttk.Frame(output)
        navigation.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(navigation, text="计算结果").pack(side="left")
        self.result_view = tk.StringVar(value="物资需求")
        self.result_selector = ttk.Combobox(navigation, textvariable=self.result_view, state="readonly", width=23)
        self.result_selector.pack(side="left", fill="x", expand=True, padx=(8, 0))
        self.result_notebook = ttk.Notebook(output, style="Results.TNotebook")
        self.result_notebook.grid(row=2, column=0, sticky="nsew")
        self.result_tables = {}
        self.result_pages = {}
        definitions = [
            ("demand", "物资需求", [("resource", "物资", 220), ("crew", "船员 / 分钟", 150), ("workers", "产业工人 / 分钟", 155), ("minute", "总需求 / 分钟", 150), ("hour", "总需求 / 小时", 150)]),
            ("ships", "各舰船需求", [("ship", "舰船", 200), ("count", "舰队中数量", 100), ("crew", "此类船员总数", 120), ("resource", "所需物资", 190), ("rate", "独立单舰 / 分钟", 175), ("group_rate", "同型舰组 / 分钟", 175)]),
            ("ship_costs", "造船材料", [("ship", "船型 / 汇总", 130), ("count", "数量", 55), ("resource", "材料", 90), ("single", "单艘用量", 90), ("amount", "该船型 / 舰队合计", 140), ("note", "来源 / 说明", 330)]),
            ("production", "生产链与配比", [("building", "产业 / 配方", 160), ("resource", "生产物资", 120), ("rate", "目标产量 / 分钟", 150), ("theory", "理论建筑数", 130), ("rounded", "建筑数", 90), ("workers", "满编工人", 120), ("inputs", "投入 / 分钟", 240)]),
            ("raw", "基础资源", [("resource", "基础资源", 270), ("rate", "每分钟需求", 170), ("hour", "每小时需求", 170), ("note", "获取方式", 340)]),
            ("base", "外部供给", [("resource", "外部供给资源", 270), ("rate", "每分钟需求", 170), ("hour", "每小时需求", 170), ("note", "供给方式 / 说明", 340)]),
            ("costs", "建造成本", [("resource", "资源", 180), ("industry", "产业建造", 120), ("ships", "舰船建造", 120), ("amount", "合计", 120), ("note", "一次性投入说明", 330)]),
            ("workers", "产业工人", [("pirate", "工人类型", 300), ("amount", "所需人数", 200), ("note", "口径", 480)]),
            ("support", "配套设施", [("building", "配送 / 配套设施", 230), ("resources", "关联物资", 300), ("count", "数量", 140), ("note", "布置要求", 420)]),
        ]
        for key, title, columns in definitions:
            page = ttk.Frame(self.result_notebook, padding=7)
            self.result_notebook.add(page, text=title)
            self.result_pages[title] = page
            page_note = {
                "demand": "本页为船员和产业工人的持续消费。生产链另含已勾选的造船配套，一次性造船材料见“造船材料”页。",
                "ship_costs": "全部为一次性材料用量。基础造船材料，未计造船建筑减免；舰船数量影响材料总量，造船产线按每种成品至少 1 座满产规划。",
                "costs": "全部为一次性投入。产业建造按取整后的生产建筑计算；舰船建造为基础造船材料，未计造船建筑减免。",
            }.get(key)
            if page_note:
                note = ttk.Label(page, text=page_note, style="Muted.TLabel", wraplength=520)
                note.pack(fill="x", pady=(0, 6))
                page.bind("<Configure>", lambda event, widget=note: widget.configure(wraplength=max(250, event.width - 20)))
            table = ProductionGroupedTable(page, columns, height=7, on_detail=self._show_production_detail) if key == "production" else Table(page, columns, height=7)
            table.pack(fill="both", expand=True)
            self.result_tables[key] = table
        warnings_page = ttk.Frame(self.result_notebook, padding=12)
        self.result_notebook.add(warnings_page, text="计算口径与提示")
        self.result_pages["计算口径与提示"] = warnings_page
        self.result_notes = self._text(warnings_page)
        self._set_text(self.result_notes, "计算后会在这里列出数据来源、模型假设和未覆盖的因素。")
        self.result_selector.configure(values=list(self.result_pages))
        self.result_selector.bind("<<ComboboxSelected>>", lambda _event: self.result_notebook.select(self.result_pages[self.result_view.get()]))
        self.result_notebook.bind("<<NotebookTabChanged>>", lambda _event: self.result_view.set(self.result_notebook.tab(self.result_notebook.select(), "text")))
        actions = ttk.Frame(output, padding=(0, 4, 0, 0))
        actions.grid(row=3, column=0, sticky="ew")
        ttk.Button(actions, text="查看结果 JSON", command=self._show_result_raw, style="Compact.TButton").pack(side="right")
        self.export_button = ttk.Button(actions, text="导出计算 CSV", command=self._export_csv, style="Compact.TButton")
        self.export_button.pack(side="right", padx=8)

    def _resize_calculator_split(self, event):
        if event.width < 900 or self._calculator_split_initialized:
            return
        self._calculator_split_initialized = True
        self.calculator_paned.sashpos(0, max(400, min(480, round(event.width * 0.4))))

    def _text(self, parent, *, height=12, mono=False):
        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True)
        widget = tk.Text(frame, wrap="word", font=("Consolas", 10) if mono else (FONT, 10), background="white", foreground=COLORS["ink"], relief="flat", padx=12, pady=12, height=height, undo=False, spacing1=2, spacing3=5)
        scrollbar = ttk.Scrollbar(frame, command=widget.yview)
        widget.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        widget.pack(side="left", fill="both", expand=True)
        widget.configure(state="disabled")
        return widget

    @staticmethod
    def _set_text(widget, text):
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        widget.configure(state="disabled")

    def _load_cache(self):
        try:
            self.loaded_cache_path = CACHE_PATH if CACHE_PATH.is_file() else BUNDLED_CACHE_PATH
            raw = read_json(self.loaded_cache_path)
            if raw:
                self._accept_dataset(raw)
                self.status.set("已载入本地缓存，可离线使用。游戏更新后请重新读取。")
            else:
                self.status.set("尚无本地缓存。请读取游戏安装目录。")
        except Exception as error:
            self.status.set("本地数据缓存读取失败，请重新读取游戏目录。")
            messagebox.showerror("缓存无法读取", f"{CACHE_PATH}\n\n{error}", parent=self)
        fleet = self.settings.get("fleet", {})
        if isinstance(fleet, dict):
            self.fleet = {str(key): value for key, value in fleet.items() if isinstance(value, int) and value >= 0}
        choices = self.settings.get("recipe_choices", {})
        self.recipe_choices = choices if isinstance(choices, dict) else {}
        self.external_resources = set(self.settings.get("external_resources", []))
        supply_choices = self.settings.get("supply_choices", {})
        self.supply_choices = dict(supply_choices) if isinstance(supply_choices, dict) and all(
            isinstance(key, str) and isinstance(value, str) for key, value in supply_choices.items()) else {}
        self.tech_levels = {str(key): int(value) for key, value in self.settings.get("tech_levels", {}).items() if isinstance(value, int) and value > 0}
        unlocked = self.settings.get("unlocked_buildings")
        self.unlocked_buildings = set(unlocked) if isinstance(unlocked, list) and all(isinstance(key, str) for key in unlocked) else None
        self._refresh_tech_button()
        self.efficiency.set(str(self.settings.get("efficiency_percent", 100)))
        include_ship_production = self.settings.get("include_ship_production", True)
        self.include_ship_production.set(include_ship_production if type(include_ship_production) is bool else True)
        self._refresh_ships()
        if self.dataset.loaded:
            self.after(250, self._check_source_version)
        if self.error_at_start:
            messagebox.showwarning("设置提示", self.error_at_start, parent=self)

    def _accept_dataset(self, raw: dict):
        model = Dataset(raw)
        if not model.loaded:
            raise ValueError("文件内没有可识别的图鉴数据。")
        self.dataset = model
        for key, variable in self.metric_values.items():
            variable.set(str(len(model.records[key])))
        metadata = model.meta
        version = first(metadata, "game_version", "version", "build_id", default="版本未标注")
        imported = first(metadata, "imported_at", "generated_at", "extracted_at", "timestamp", default="")
        self.source_label.configure(text=f"数据：{version}" + (f"  ·  读取时间 {imported}" if imported else "  ·  本地缓存"))
        self.source_label.configure(foreground=COLORS["muted"])
        source_text = "程序内置数据快照（随 EXE 分发）" if self.loaded_cache_path == BUNDLED_CACHE_PATH and self.loaded_cache_path != CACHE_PATH else str(self.loaded_cache_path)
        lines = [f"当前数据文件\n{source_text}", f"更新后缓存目录\n{DATA_DIR}", ""]
        labels = {"game_dir": "游戏目录", "game_path": "游戏目录", "game_version": "游戏版本", "version": "数据版本", "build_id": "Steam Build ID", "imported_at": "读取时间", "generated_at": "生成时间", "extracted_at": "提取时间", "schema_version": "数据格式版本", "source_hash": "数据指纹", "source_sha256": "来源 SHA-256", "language": "文本语言", "extractor_version": "读取器版本", "warnings": "读取提示"}
        for key, value in metadata.items():
            lines.append(f"{labels.get(key, key)}\n{display(value)}\n")
        if not metadata:
            lines.append("这份数据没有版本信息。可重新读取游戏目录以核对来源。")
        self._set_text(self.metadata_text, "\n".join(lines))
        self._refresh_category_labels()
        self._refresh_reference()
        self._refresh_ships()
        self._mark_result_stale()

    def _refresh_category_labels(self):
        selected = self.category_list.curselection()
        self.category_list.delete(0, "end")
        for key, label, _aliases in Dataset.CATEGORIES:
            self.category_list.insert("end", f"  {label}  {len(self.dataset.records[key])}")
        self.category_list.selection_set(selected[0] if selected else 0)

    def _select_category(self, _event=None):
        selected = self.category_list.curselection()
        if selected:
            self.category = Dataset.CATEGORIES[selected[0]][0]
            self._refresh_reference()

    def _brief(self, row: dict, category: str) -> tuple:
        kind = first(row, "category", "type", "tier", "level", default="")
        if category == "recipes":
            inputs = self.dataset.pairs_text(row.get("inputs"))
            outputs = self.dataset.pairs_text(row.get("outputs"))
            duration = first(row, "cycle_seconds", "duration_seconds", "production_time", default="")
            brief = f"{inputs} → {outputs}" + (" / 游戏分钟" if duration == 60 else f" / {display(duration)} 秒统计基准" if duration != "" else "")
            if row.get("category") == "distribution_without_output_item":
                brief = "配送物资：" + "、".join(self.dataset.label(item) for item in (row.get("inputs") or {}))
        elif category == "ships":
            crew = self._crew_capacity(row)
            tier = self._crew_tier(row)
            brief = f"满员 {display(crew)} 人 · 船员 {display(tier)}"
        elif category == "buildings":
            workforce = first(row, "workforce", "workers", default=None)
            brief = "劳动力 " + self.dataset.pairs_text(workforce) if workforce is not None else self.dataset.pairs_text(first(row, "build_cost", "construction_cost", "construction", "cost", default={}))
        elif category == "technologies":
            locations = row.get("compass_locations", [])
            kind = "、".join(dict.fromkeys(location["category_name"] for location in locations)) or "未归类"
            positions = "、".join(dict.fromkeys(
                f"{location['category_name']}第 {location['ring']} 环" for location in locations))
            brief = f"{positions or '未标明环位'} · 最高加成 {self._technology_max(row)} 级"
        else:
            brief = display(first(row, "description", "notes", "name_en", "id", default=""))
        return named(row), CATEGORY_NAMES.get(str(kind), display(kind)), brief.replace("\n", " ")

    def _refresh_reference(self):
        if not hasattr(self, "reference_table"):
            return
        query = self.search.get().strip().casefold()
        terms = query.split()
        records = self.dataset.records.get(self.category, [])
        filtered = []
        for record in records:
            haystack = json.dumps(record, ensure_ascii=False).casefold()
            if all(term in haystack for term in terms):
                filtered.append(record)
        self.reference_rows = {str(index): record for index, record in enumerate(filtered)}
        self.reference_table.populate([self._brief(record, self.category) for record in filtered], list(self.reference_rows))
        self.reference_count.configure(text=f"显示 {len(filtered)} / {len(records)} 个条目  ·  双击可展开")
        if filtered:
            self.reference_table.tree.selection_set("0")
            self._select_reference()
        else:
            self.detail_title.configure(text="没有匹配条目" if query else "尚无数据")
            self._set_text(self.detail_text, "尝试缩短关键词，或切换分类。" if query else "读取游戏目录后，这里会显示真实游戏数据。")
            self._set_text(self.raw_text, "")

    def _record_details(self, record: dict) -> str:
        parts = []
        for key, value in record.items():
            if key in {"raw", "properties", "raw_properties", "serialized_raw"}:
                continue
            label = FIELD_NAMES.get(key, key)
            if key == "inputs" and record.get("category") == "distribution_without_output_item":
                label = "配送物资清单（不作为每分钟消耗量）"
                text = "、".join(self.dataset.label(item) for item in (value or {}))
            elif key in {"inputs", "outputs", "build_cost", "construction_cost", "construction", "cost", "consumption", "consumption_per_minute", "workers", "hiring_cost"}:
                text = self.dataset.pairs_text(value)
            elif key == "crew" and isinstance(value, dict):
                label = "各类型可选人数上限（不可直接相加）"
                text = self.dataset.pairs_text(value)
            elif key == "crew_slots" and isinstance(value, list):
                chunks = []
                for slot in value:
                    if not isinstance(slot, dict):
                        continue
                    lines = [f"该组总人数上限：{display(slot.get('capacity'))}"]
                    caps = slot.get("per_type_capacities", {})
                    if caps:
                        lines.append("各类型配额：" + self.dataset.pairs_text(caps))
                    else:
                        lines.append("可用类型：" + "、".join(self.dataset.label(item) for item in slot.get("allowed_pirate_ids", [])))
                    chunks.append("\n".join(lines))
                text = "\n\n".join(chunks) or "未提供船员配额"
            elif key == "needs" and isinstance(value, list):
                chunks = []
                for need in value:
                    if not isinstance(need, dict):
                        chunks.append(str(need))
                        continue
                    resource = self.dataset.label(need.get("resource_id", "未指定物资"))
                    lines = [resource, self._curve_text(need.get("curve"))]
                    if need.get("distributor_building_id"):
                        lines.append("配送建筑：" + self.dataset.label(need["distributor_building_id"]))
                    chunks.append("\n".join(lines))
                text = "\n\n".join(chunks) or "该条目没有列出需求物资"
            elif key in {"curve", "consumption_curve"}:
                text = self._curve_text(value)
            elif key == "cycle_seconds":
                text = f"{display(value)} 秒" + ("（按每游戏分钟归一化统计，不代表生产动画或批次时长）" if value == 60 else "（统计基准）")
            elif key == "levels" and isinstance(value, list):
                text = "\n\n".join(f"{entry.get('level', '?')} 级\n{self._technology_effect(record, entry.get('level', 0))}" for entry in value if isinstance(entry, dict))
            elif key == "level_mode":
                text = "以所选等级的效果替换较低等级" if value == "replace" else "累计已选等级及其较低等级的效果" if value == "cumulative" else display(value)
            elif key == "evidence" and isinstance(value, dict):
                lines = []
                if value.get("container"):
                    lines.append("来源封包：" + str(value["container"]))
                if value.get("asset_sha256"):
                    lines.append("资产 SHA-256：" + str(value["asset_sha256"]))
                if value.get("fields"):
                    lines.append(f"{len(value['fields'])} 个字段保留了文件偏移证据，可在“原始字段”中查看。")
                text = "\n".join(lines) or self._friendly_nested(value)
            elif key == "configs" and isinstance(value, list):
                chunks = []
                for config in value:
                    if isinstance(config, dict):
                        chunks.append(str(first(config, "native_class", "class", "name", default="配置")) + "\n" + self._friendly_nested(config.get("properties", {})))
                text = "\n\n".join(chunks) or "未提供附加配置"
            elif key.endswith("_ids") and isinstance(value, list):
                text = "\n".join(self.dataset.label(item) for item in value) or "未列出"
            elif key == "category":
                text = CATEGORY_NAMES.get(str(value), display(value))
            elif key in {"building_id", "resource_id", "crew_type_id", "pirate_id", "crew_type"} and isinstance(value, str):
                text = self.dataset.label(value)
            elif isinstance(value, (dict, list)):
                text = self._friendly_nested(value)
            else:
                text = display(value)
            parts.append(f"{label}\n{text}")
        return "\n\n".join(parts)

    def _curve_text(self, curve):
        if not isinstance(curve, dict):
            return "尚未读取到需求曲线"
        if "per_person" in curve:
            return f"每人每游戏分钟：{display(curve['per_person'])}"
        keys = curve.get("keys", curve.get("Keys", []))
        if not keys:
            return "没有可用曲线关键点"
        points = [f"{display(first(item, 'time', 'Time'))} 人 → {display(first(item, 'value', 'Value'))} / 游戏分钟" for item in keys if isinstance(item, dict)]
        modes = {0: "线性", 1: "阶梯", 2: "三次曲线", 3: "未指定"}
        interpolation = list(dict.fromkeys(modes.get(first(item, "interp_mode", "InterpMode", default=0), "其他") for item in keys[:-1] if isinstance(item, dict)))
        extrapolation = {0: "循环", 1: "带偏移循环", 2: "往返循环", 3: "线性外推", 4: "保持端点值", 5: "未指定"}
        post = first(curve, "post_infinity_extrap", "PostInfinityExtrap", default=4)
        text = "\n".join(points)
        if interpolation:
            text += "\n点间规则：" + "、".join(interpolation)
        text += "\n超出末点：" + extrapolation.get(post, display(post))
        return text

    def _friendly_nested(self, value, depth=0):
        indent = "  " * depth
        if isinstance(value, dict):
            rows = []
            for key, item in value.items():
                if key in {"raw", "evidence", "serialized_raw"}:
                    continue
                label = FIELD_NAMES.get(key, key)
                if isinstance(item, (dict, list)):
                    rows.append(f"{indent}{label}\n{self._friendly_nested(item, depth + 1)}")
                else:
                    text = self.dataset.label(item) if isinstance(item, str) and item in self.dataset.by_id else display(item)
                    rows.append(f"{indent}{label}：{text}")
            return "\n".join(rows) or "未列出"
        if isinstance(value, list):
            return "\n".join(self._friendly_nested(item, depth) if isinstance(item, (dict, list)) else indent + self.dataset.label(item) for item in value) or "未列出"
        return indent + display(value)

    def _select_reference(self, _event=None):
        selected = self.reference_table.tree.selection()
        if selected and selected[0] in self.reference_rows:
            record = self.reference_rows[selected[0]]
            self.detail_title.configure(text=named(record))
            self._set_text(self.detail_text, self._record_details(record))
            self._set_text(self.raw_text, json.dumps(record, ensure_ascii=False, indent=2))

    def _open_selected_detail(self):
        selected = self.reference_table.tree.selection()
        if not selected:
            return
        record = self.reference_rows.get(selected[0])
        if record:
            self._text_window(named(record), self._record_details(record))

    def _crew_capacity(self, row: dict):
        value = first(row, "total_crew_capacity", "crew_capacity", "max_crew", "crew_count", "max_crew_count", default=None)
        if value is None and isinstance(row.get("crew"), dict):
            value = first(row["crew"], "capacity", "count", "max", default=None)
        return value

    def _crew_tier(self, row: dict):
        try:
            module = importlib.import_module("calculator")
            resolver = getattr(module, "resolve_ship_crew", None)
            if callable(resolver):
                resolved = resolver(self.dataset.raw, row_id(row))
                if resolved:
                    return "、".join(f"{self.dataset.label(identifier)} × {display(amount)}" for identifier, amount in resolved.items())
        except (ImportError, ValueError, KeyError, TypeError, AttributeError):
            pass
        value = first(row, "max_crew_tier", "crew_tier", "crew_type_id", "crew_type", "pirate_id", default=None)
        if isinstance(value, str):
            return self.dataset.label(value)
        if value is None and isinstance(row.get("crew_slots"), list):
            labels = []
            pirate_map = {row_id(pirate): pirate for pirate in self.dataset.records["pirates"]}
            for slot in row["crew_slots"]:
                if not isinstance(slot, dict):
                    continue
                eligible = [pirate_map[key] for key in slot.get("allowed_pirate_ids", []) if key in pirate_map]
                if not eligible:
                    continue
                def order(pirate):
                    tier = first(pirate, "tier", "level", default=None)
                    return float(tier) if isinstance(tier, (int, float)) else -1
                highest = max(eligible, key=order)
                capacity = slot.get("per_type_capacities", {}).get(row_id(highest))
                total = slot.get("capacity", self._crew_capacity(row))
                mixed = isinstance(capacity, (int, float)) and isinstance(total, (int, float)) and capacity < total
                labels.append(named(highest) + ("等，按配额填充" if mixed else ""))
            if labels:
                return "、".join(labels)
        if value is None and isinstance(row.get("crew"), dict):
            names = []
            for category, count in row["crew"].items():
                if not isinstance(count, (int, float)) or count <= 0:
                    continue
                matching = [pirate for pirate in self.dataset.records["pirates"] if str(pirate.get("category")) == str(category)]
                if matching:
                    def tier_number(pirate):
                        tier = first(pirate, "tier", "level", default=0)
                        try:
                            return float(tier)
                        except (ValueError, TypeError):
                            return 0
                    highest = max(matching, key=tier_number)
                    names.append(named(highest))
                else:
                    names.append(self.dataset.label(category))
            return "、".join(names) or None
        return value

    def _refresh_ships(self):
        if not hasattr(self, "ship_table"):
            return
        self._cancel_edit()
        self.ship_rows = {row_id(row): row for row in self.dataset.records["ships"] if self.show_other_ships.get() or self._is_calculable_ship(row)}
        entries = []
        for identifier, record in self.ship_rows.items():
            label = named(record) + ("（非默认计算对象）" if not self._is_calculable_ship(record) else "")
            entries.append({"id": identifier, "record": record, "label": label,
                            "tier": self._crew_tier(record), "count": self.fleet.get(identifier, 0)})
        self.ship_table.populate_ships(entries)

    def _is_calculable_ship(self, ship):
        if any(ship.get(flag) is False for flag in ("playable", "is_player_ship", "calculable")):
            return False
        capacity = self._crew_capacity(ship)
        if isinstance(capacity, (int, float)) and capacity > 0:
            return bool(ship.get("crew_slots") or ship.get("crew"))
        return ship.get("calculable") is True

    def _ship_selected(self, _event=None):
        selected = self.ship_table.tree.selection()
        if selected and selected[0] in self.ship_rows:
            self.quantity.set(str(self.fleet.get(selected[0], 0)))
            if self.calculation_scope.get() != "整个舰队":
                self._mark_result_stale()

    @staticmethod
    def _parse_quantity(value: str) -> int:
        text = value.strip()
        if not text.isascii() or not text.isdecimal():
            raise ValueError("舰船数量必须是 0 到 1,000,000 之间的整数。")
        number = int(text)
        if number > 1000000:
            raise ValueError("单种舰船数量不能超过 1,000,000。")
        return number

    def _apply_quantity(self):
        selected = self.ship_table.tree.selection()
        if not selected or selected[0] not in self.ship_rows:
            messagebox.showinfo("选择舰船", "先在舰船表格中选择一行。", parent=self)
            return
        try:
            self.fleet[selected[0]] = self._parse_quantity(self.quantity.get())
        except ValueError as error:
            messagebox.showerror("数量无效", str(error), parent=self)
            return
        self._refresh_ships()
        self._mark_result_stale()

    def _edit_ship_count(self, event=None):
        tree = self.ship_table.tree
        if event is not None and getattr(event, "keysym", None) != "Return":
            identifier = tree.identify_row(event.y)
        else:
            selection = tree.selection()
            identifier = selection[0] if selection else ""
        if not identifier or identifier not in self.ship_rows:
            return
        self._cancel_edit()
        tree.selection_set(identifier)
        bounds = tree.bbox(identifier, "count")
        if not bounds:
            return
        x, y, width, height = bounds
        variable = tk.StringVar(value=str(self.fleet.get(identifier, 0)))
        editor = ttk.Entry(tree, textvariable=variable)
        editor.place(x=x, y=y, width=width, height=height)
        editor.focus_set()
        editor.select_range(0, "end")
        self.edit_widget = editor

        def commit(_event=None):
            if self.edit_widget is not editor:
                return
            try:
                quantity = self._parse_quantity(variable.get())
            except ValueError:
                editor.bell()
                self.status.set("数量无效：请输入非负整数。按 Esc 取消本次编辑。")
                editor.focus_set()
                return "break"
            self.fleet[identifier] = quantity
            self.quantity.set(str(quantity))
            self._cancel_edit()
            self._refresh_ships()
            self._mark_result_stale()
            return "break"
        editor.bind("<Return>", commit)
        editor.bind("<FocusOut>", commit)
        editor.bind("<Escape>", lambda _event: self._cancel_edit())

    def _cancel_edit(self):
        if self.edit_widget is not None:
            editor, self.edit_widget = self.edit_widget, None
            editor.destroy()

    def _zero_fleet(self):
        self.fleet = {}
        self.quantity.set("0")
        self._refresh_ships()
        self._mark_result_stale()

    def _mark_result_stale(self):
        if self.result is not None:
            self.result_is_stale = True
            self.result_summary.set("配置已改变，以下为上次结果：\n" + self.result_summary_base)
            self.status.set("当前配置尚未计算。")

    def _calculation_options(self) -> dict:
        try:
            efficiency = float(self.efficiency.get()) / 100
        except ValueError as error:
            raise ValueError("生产效率请输入数字，例如 100 或 150。") from error
        if not math.isfinite(efficiency) or not 0 < efficiency <= 100:
            raise ValueError("生产效率必须大于 0%，且不超过 10,000%。")
        return {"efficiency": efficiency, "recipe_choices": dict(self.recipe_choices), "external_resources": sorted(self.external_resources), "supply_choices": dict(self.supply_choices), "tech_levels": dict(self.tech_levels), "unlocked_buildings": None if self.unlocked_buildings is None else sorted(self.unlocked_buildings), "include_ship_production": self.include_ship_production.get()}

    def _apply_technology_configuration(self, levels, snapshot=None):
        """Commit technology and its automatic routes together after validation."""
        from production_routes import apply_production_preferences
        unlocked = self.unlocked_buildings
        if snapshot is not None and "unlocked_buildings" in snapshot:
            values = snapshot["unlocked_buildings"]
            if not isinstance(values, list) or any(not isinstance(key, str) for key in values):
                raise ValueError("读取的建筑解锁状态不完整，未应用本次设置。")
            unlocked = set(values)
        proposal = apply_production_preferences(self.dataset.raw, {
            "recipe_choices": dict(self.recipe_choices), "external_resources": sorted(self.external_resources),
            "supply_choices": dict(self.supply_choices), "tech_levels": dict(levels),
            "unlocked_buildings": None if unlocked is None else sorted(unlocked),
        })
        self.tech_levels = dict(levels)
        self.unlocked_buildings = None if unlocked is None else set(unlocked)
        self.recipe_choices = dict(proposal["recipe_choices"])
        self.external_resources = set(proposal["external_resources"])
        self.supply_choices = dict(proposal["supply_choices"])
        self.route_recommendations = list(proposal.get("recommendations", []))
        self.status.set("；".join(proposal.get("warnings", [])) or
                        f"科技已保存，已自动调整 {len(proposal.get('changes', []))} 项生产来源；请重新计算。")

    def _refresh_tech_button(self):
        if hasattr(self, "tech_button"):
            count = sum(1 for level in self.tech_levels.values() if level > 0)
            self.tech_button.configure(text=f"建筑科技（{count} 项）" if count else "建筑科技（未选）")

    @staticmethod
    def _technology_max(technology):
        value = first(technology, "max_level", "max_rank", default=None)
        if isinstance(value, int) and value >= 0:
            return value
        levels = technology.get("levels", [])
        if isinstance(levels, dict):
            values = []
            for level in levels:
                try:
                    values.append(int(level))
                except (ValueError, TypeError):
                    pass
            return max(values, default=0)
        return max((int(level.get("level", 0)) for level in levels if isinstance(level, dict) and str(level.get("level", "")).isdecimal()), default=0)

    def _technology_effect(self, technology, level):
        levels = technology.get("levels", [])
        if isinstance(levels, dict):
            selected = levels.get(str(level), levels.get(level, {}))
            selected = selected if isinstance(selected, dict) else {"effects": selected}
        else:
            selected = next((item for item in levels if isinstance(item, dict) and item.get("level") == level), {})
        effects = selected.get("effects", technology.get("effects", []))
        if isinstance(effects, dict):
            effects = [effects]
        parts = []
        labels = {"production_speed": "生产速度", "production_efficiency": "生产效率", "efficiency": "生产效率", "productivity": "生产效率", "production_rate": "生产速度", "cycle_time": "生产周期", "workforce": "劳动力", "output": "产量", "output_add": "每分钟产出增加", "output_multiplier": "产出倍率", "input_multiplier": "投入倍率", "speed_multiplier": "生产速度倍率", "workforce_multiplier": "劳动力倍率", "workers_multiplier": "工人人数倍率", "cycle_multiplier": "统计周期倍率", "construction_multiplier": "建造成本倍率", "workers_add": "工人人数增加", "output_percent": "产出比例加成", "input_percent": "投入比例变化", "speed_percent": "生产速度加成", "speed_add": "生产速度加成"}
        for effect in effects:
            if not isinstance(effect, dict):
                parts.append(str(effect))
                continue
            target = first(effect, "target_ids", "building_ids", "target_id", "building_id", "target", default="未限定建筑")
            if isinstance(target, list):
                target_text = "、".join(self.dataset.label(item) for item in target)
            else:
                target_text = self.dataset.label(target)
            kind = str(first(effect, "kind", "type", default="效果"))
            value = first(effect, "value", "amount", default=None)
            if kind == "network_level":
                raw = effect.get("raw", {})
                connectors = first(effect, "connectors", "network_connectors", default=raw.get("NetworkConnectors", []))
                connector_names = {"CliffPath": "崖壁步道", "Road": "道路", "Bridge": "桥梁", "Ladder": "梯子", "BuildingFootprint": "建筑占地", "BuildingInteriorFootprint": "建筑内部", "AerialLift": "空中索道", "Crane": "吊机", "ZipLine": "滑索"}
                connector_text = "、".join(connector_names.get(str(item).split("::")[-1], str(item).split("::")[-1]) for item in connectors)
                network_level = value if value is not None else raw.get("LevelValue", level)
                parts.append(f"{connector_text or '运输网络'} · 连接等级 {display(network_level)}（运输效果，不改变基础产率）")
            elif kind == "deposit_capacity_percent":
                if value is None:
                    value = effect.get("raw", {}).get("ModificationPercent")
                percentage = f"{display(value * 100)}%" if isinstance(value, (int, float)) else "待核对"
                parts.append(f"{target_text} · 可采资源储量增加 {percentage}（不改变每分钟基础产率）")
            elif kind == "replace_recipe":
                raw = effect.get("raw", {})
                old_ids = first(effect, "old_recipe_ids", default=raw.get("RuleToReplace", []))
                new_id = first(effect, "new_recipe_id", default=raw.get("NewProductionRule"))
                if old_ids == [new_id]:
                    parts.append(f"{target_text} · 配方替换前后相同，当前物料配比不变")
                else:
                    old_text = "、".join(self.dataset.label(item) for item in old_ids)
                    parts.append(f"{target_text} · 替换配方：{old_text} → {self.dataset.label(new_id)}")
            elif kind == "unsupported":
                property_name = first(effect, "property", "modifier_class", default="此项科技效果")
                parts.append(f"{target_text} · {property_name}（尚未纳入计算）")
            elif (kind.endswith("_percent") or kind == "speed_add") and isinstance(value, (int, float)):
                parts.append(f"{target_text} · {labels.get(kind, kind)} {display(value * 100)}%")
            else:
                parts.append(f"{target_text} · {labels.get(kind, kind)} {display(value)}")
        text = "；".join(parts) if parts else str(first(technology, "description", "notes", default="此等级效果尚未读取；计算器将标注未覆盖项。"))
        if technology.get("level_mode") == "cumulative":
            text = "本级新增效果（与较低等级累计）：" + text
        return text

    def _technology_options(self):
        from technology_ui import show_technology_dialog
        return show_technology_dialog(self)

    def _production_options(self):
        if not self.dataset.loaded:
            messagebox.showinfo("尚无数据", "请先读取游戏目录。", parent=self)
            return None
        return ProductionPathsDialog(self)

    def _calculate(self):
        if self.busy:
            return
        if not self.dataset.loaded:
            messagebox.showinfo("尚无数据", "请先读取游戏目录。", parent=self)
            return
        try:
            options = self._calculation_options()
            fleet, scope = self._calculation_selection()
        except Exception as error:
            messagebox.showerror("无法完成计算", str(error), parent=self)
            self.status.set("计算未完成，请检查输入或数据。")
            return
        snapshot = self.dataset.raw
        self.busy = True
        self.busy_kind = "calculate"
        self.calculate_button.configure(state="disabled")
        self.import_button.configure(state="disabled")
        self.progress.pack(side="right", padx=20)
        self.progress.start(14)
        self.status.set("正在计算舰队、产业配比与工人供给循环……")

        def worker():
            try:
                result = compute_fleet(snapshot, fleet, options)
                self.event_queue.put(("calculation_success", (result, fleet, options, scope)))
            except Exception as error:
                self.event_queue.put(("calculation_error", str(error)))
        threading.Thread(target=worker, name="fleet-calculation", daemon=True).start()

    def _calculation_selection(self):
        mode = self.calculation_scope.get()
        if mode == "整个舰队":
            fleet = {key: value for key, value in self.fleet.items() if value > 0}
            if not fleet:
                raise ValueError("舰队为空。请至少填写一艘舰船，或选择船型后计算单艘方案。")
            return fleet, "整个舰队"
        selected = self.ship_table.tree.selection()
        if not selected or selected[0] not in self.ship_rows:
            raise ValueError("请先在舰船表格中选择要计算的船型。")
        identifier = selected[0]
        label = self.dataset.label(identifier)
        if mode == "选中船型：单艘":
            return {identifier: 1}, f"单艘 {label}"
        quantity = self.fleet.get(identifier, 0)
        if quantity <= 0:
            raise ValueError("所选船型的舰队数量为 0。请填写数量，或将计算范围改为单艘。")
        return {identifier: quantity}, f"{label} 舰组"

    def _result_records(self, result: dict, *keys: str) -> list[dict]:
        for key in keys:
            if key in result:
                value = result[key]
                if isinstance(value, dict):
                    records = []
                    for identifier, item in value.items():
                        if isinstance(item, dict):
                            record = dict(item)
                            record.setdefault("resource_id", identifier)
                        else:
                            record = {"resource_id": identifier, "rate_per_minute": item, "amount": item}
                        records.append(record)
                    return records
                return record_list(value)
        return []

    def _resource_label(self, row: dict) -> str:
        return self.dataset.label(first(row, "resource_id", "resource", "item_id", "id", "name", default="—"))

    def _rate(self, row: dict):
        return first(row, "rate_per_minute", "per_minute", "amount_per_minute", "required_per_minute", "demand_per_minute", "output_per_minute", "rate", default=None)

    @staticmethod
    def _hour(rate):
        return rate * 60 if isinstance(rate, (int, float)) else None

    def _render_result(self, result: dict, fleet: dict | None = None, options: dict | None = None, scope: str = "整个舰队"):
        fleet = dict(self.fleet) if fleet is None else dict(fleet)
        options = self._calculation_options() if options is None else dict(options)
        self.result_fleet = fleet
        self.result_options = options
        self.result_scope = scope
        self.result_data_meta = dict(self.dataset.meta)
        self.result_is_stale = False
        self.export_tables = []
        demand = self._result_records(result, "demands", "demand", "crew_demand", "total_demand", "consumption")
        crew_rates = {str(first(item, "resource_id", "id", default="")): self._rate(item) for item in self._result_records(result, "crew_demands")}
        worker_rates = {str(first(item, "resource_id", "id", default="")): self._rate(item) for item in self._result_records(result, "worker_demands")}
        rows = []
        for item in demand:
            rate = self._rate(item)
            identifier = str(first(item, "resource_id", "id", default=""))
            crew_rate = crew_rates.get(identifier, 0) if "crew_demands" in result else None
            worker_rate = worker_rates.get(identifier, 0) if "worker_demands" in result and result.get("status") != "incomplete" else None
            rows.append((self._resource_label(item), crew_rate, worker_rate, rate, self._hour(rate)))
        self._set_result_table("demand", "物资需求", rows)
        ship_records = self._result_records(result, "ships", "fleet", "per_ship", "ship_results")
        rows = []
        for item in ship_records:
            identifier = first(item, "ship_id", "id", "name", default="")
            label = self.dataset.label(identifier)
            count = first(item, "count", "quantity", "ship_count", default=fleet.get(str(identifier), None))
            crew = first(item, "total_crew", "crew_total", "crew", "crew_count", default=None)
            per_ship_demands = self._result_records(item, "per_ship_demands", "demands", "demand", "consumption", "needs")
            group_rates = {str(first(supply, "resource_id", "id", default="")): self._rate(supply) for supply in self._result_records(item, "demands", "demand")}
            if per_ship_demands:
                for supply in per_ship_demands:
                    resource_id = str(first(supply, "resource_id", "id", default=""))
                    rows.append((label, count, crew, self._resource_label(supply), self._rate(supply), group_rates.get(resource_id)))
            else:
                rows.append((label, count, crew, self._resource_label(item) if "resource_id" in item else "—", self._rate(item), None))
        self._set_result_table("ships", "单舰与同型舰组需求参考", rows)
        self._render_ship_construction(result, ship_records, fleet, options)
        production = self._result_records(result, "production", "production_plan", "industries", "buildings")
        def production_entry(item):
            building = first(item, "building_id", "building", "recipe_id", "recipe", "name", default="—")
            inputs = first(item, "inputs_per_minute", "input_rates", "inputs", default={})
            values = (self.dataset.label(building), self._resource_label(item), self._rate(item), first(item, "theoretical", "theoretical_buildings", "theoretical_count", "exact_buildings", "buildings_exact", "count_exact", default=None), first(item, "rounded_buildings", "building_count", "buildings_ceil", "count_ceil", "count", default=None), item.get("workers_total"), self.dataset.pairs_text(inputs))
            return {"values": values, "record": dict(item), "categories": self._production_memberships(item)}
        production_entries = [production_entry(item) for item in production]
        production_chains = []
        for chain in self._result_records(result, "production_chains"):
            production_chains.append({**chain, "entries": [production_entry(item) for item in chain.get("buildings", [])],
                                      "external_text": self.dataset.pairs_text({item["resource_id"]: self._rate(item) for item in chain.get("base_resources", [])})})
        production_table = self.result_tables["production"]
        production_table.populate_production(production_entries, self.dataset.raw.get("menu_categories", []), production_chains)
        self.export_tables.append(("生产链与配比", ["类别", *[column[1] for column in production_table.spec]], production_table.export_rows()))
        self.export_tables.append(("生产链概览", ["最终物资", "生产目标 / 分钟", "建筑数", "工人数", "外部供给 / 分钟", "供给方式"], production_table.export_chain_summaries()))
        self.export_tables.append(("生产链建筑明细", ["所属生产链", "该链生产目标 / 分钟", "类别", *[column[1] for column in production_table.spec]], production_table.export_chain_rows()))
        raw_resources = self._result_records(result, "raw_resources")
        rows = [(self._resource_label(item), self._rate(item), self._hour(self._rate(item)), first(item, "source_kind", "note", default="基础资源")) for item in raw_resources]
        self._set_result_table("raw", "基础资源", rows)
        bases = self._result_records(result, "base_resources", "base_inputs", "external_inputs")
        rows = []
        supply_details = []
        supply_plan = result.get("supply_routes", [])
        for item in bases:
            rate = self._rate(item)
            resource = item.get("resource_id")
            plans = [plan for plan in supply_plan if resource in plan.get("resource_ids", [])]
            note = first(item, "note", "source", "reason", default="需要从库存、贸易或其他岛屿补给")
            detail = []
            if plans:
                supplied = sum(plan.get("outputs_per_minute", {}).get(resource, 0) for plan in plans)
                remaining = max(0, rate - supplied)
                note = f"手动补给 {display(supplied)}/分钟；剩余缺口 {display(remaining)}/分钟（双击查看）"
                detail = [f"物资：{self._resource_label(item)}", f"总外部需求：{display(rate)} / 游戏分钟",
                          f"所选途径可提供：{display(supplied)} / 游戏分钟", f"剩余外部缺口：{display(remaining)} / 游戏分钟"]
                detail.extend(self._supply_plan_detail(plan) for plan in plans)
            rows.append((self._resource_label(item), rate, self._hour(rate), note))
            supply_details.append("\n\n".join(detail))
        self._set_result_table("base", "外部供给", rows)
        self.supply_details_by_node = dict(zip(self.result_tables["base"].tree.get_children(), supply_details))
        self.result_tables["base"].tree.bind("<Double-1>", self._show_supply_detail)
        if supply_plan:
            self.export_tables.append(("手动补给账单", ["途径", "物资", "所需操作/分钟", "可执行操作/分钟", "每分钟投入", "每分钟可获得", "剩余外部缺口/分钟", "冷却/游戏秒", "共享冷却事件", "说明"], [
                (plan.get("name", plan.get("route_id")), "、".join(self.dataset.label(resource) for resource in plan.get("resource_ids", [])),
                 plan.get("required_operations_per_minute"), plan.get("operations_per_minute"), self.dataset.pairs_text(plan.get("inputs_per_minute", {})),
                 self.dataset.pairs_text(plan.get("outputs_per_minute", {})), self.dataset.pairs_text(plan.get("remaining_external_per_minute", {})),
                 plan.get("cooldown_seconds"), plan.get("cooldown_group_id"), plan.get("note", "")) for plan in supply_plan]))
        costs = self._result_records(result, "construction_costs", "build_costs", "building_costs", "costs")
        industry_amounts = {str(first(item, "resource_id", "id", default="")):
                            first(item, "amount", "quantity", "total", "cost", default=None) for item in costs}
        ship_amounts = {str(item["resource_id"]): item.get("amount") for item in self._result_records(result, "ship_construction_costs")}
        rows = []
        for resource in sorted(set(industry_amounts) | set(ship_amounts), key=self.dataset.label):
            industry = industry_amounts.get(resource, 0)
            ships_amount = ship_amounts.get(resource, 0)
            total = industry + ships_amount if isinstance(industry, (int, float)) and isinstance(ships_amount, (int, float)) else None
            note = "基础造船材料，未计造船建筑减免；产业按取整建筑"
            if not result.get("ship_construction_complete", False):
                note = "舰船造价未全部确认，当前仅列已知用量；" + note
            rows.append((self.dataset.label(resource), industry, ships_amount, total, note))
        self._set_result_table("costs", "建造成本", rows)
        workers = self._result_records(result, "workers")
        self._set_result_table("workers", "产业工人", [(self.dataset.label(first(item, "pirate_id", "id", "name", default="—")), first(item, "count", "amount", default=None), "向上取整后的生产建筑全部满编；工人供给已参与生产链计算") for item in workers])
        support = self._result_records(result, "support_buildings")
        self._set_result_table("support", "配套设施", [(self.dataset.label(first(item, "building_id", "id", "name", default="—")), "、".join(self.dataset.label(identifier) for identifier in item.get("resource_ids", [])), item.get("count") if item.get("count") is not None else "按覆盖范围配置", item.get("note", "数量取决于岛屿布局与服务覆盖范围。")) for item in support])
        summary = first(result, "summary", "totals", default={})
        if not isinstance(summary, dict):
            summary = {}
        ships = sum(fleet.values())
        crew_total = first(summary, "total_crew", "crew", "crew_count", default=first(result, "total_crew", "crew_total", default=None))
        buildings_total = first(summary, "total_buildings", "rounded_buildings", "building_count", default=sum(item.get("count", 0) for item in production if isinstance(item.get("count", 0), (int, float))) if production else None)
        text = f"{scope}  ·  {ships:,} 艘舰船"
        if crew_total is not None:
            text += f"  ·  {display(crew_total)} 名船员"
        if buildings_total is not None:
            text += f"  ·  {display(buildings_total)} 座生产建筑"
        if result.get("total_workers"):
            text += f"  ·  {display(result['total_workers'])} 名产业工人"
        text += f"  ·  基础生产效率 {display(options.get('efficiency', 1) * 100)}%  ·  已选科技 {len(options.get('tech_levels', {}))} 项"
        if result.get("status") == "incomplete":
            text = "结果不完整：有数据未确认，请查看提示。  " + text
        self.result_summary_base = text
        self.result_summary.set(text)
        note_parts = []
        if supply_plan:
            note_parts.append("手动补给\n外部供给表保留原总需求；手动获取量和剩余缺口另列。每分钟操作次数为长期平均规划，实际需逐次手动领取。\n\n" + "\n\n".join(self._supply_plan_detail(plan) for plan in supply_plan))
        for key, title in [("warnings", "提示"), ("assumptions", "计算假设"), ("limitations", "适用边界"), ("notes", "说明"), ("metadata", "计算元数据")]:
            value = result.get(key)
            if value:
                if isinstance(value, list):
                    value = "\n".join(f"• {display(item)}" for item in value)
                elif isinstance(value, dict):
                    value = json.dumps(value, ensure_ascii=False, indent=2)
                note_parts.append(title + "\n" + str(value))
        note_parts.append("单位与舍入\n物资需求页只列人口真实持续消费，统一显示为每分钟 / 每小时；造船材料与建造成本均为一次性投入。每种最终物资的生产链分别向上取整，最后统一加总；建筑、工人和原料需求以这些取整结果计算。理论建筑数和工人数可在生产行明细或 CSV 中查看。\n\n造船配套\n"
                          + ("本次计入造船配套：每种可生产的造船成品产业至少 1 座满产，并配齐上游供料；与人口消费取较高目标。增加舰船数量增加一次性材料用量，不单独倍增这条最低产线，也没有预设备料时长。" if options.get("include_ship_production", True) else "本次不计造船配套产业，仍完整统计一次性造船材料。")
                          + "基础造船材料，未计造船建筑减免。\n\n人数与需求\n单舰为独立配置参考，不能直接相加得到总需求。总舰队按聚合人数代入游戏需求曲线重新计算。")
        if not demand and not production:
            note_parts.insert(0, "计算组件没有返回可识别的需求或生产表，请查看结果 JSON。")
        selected_tech = options.get("tech_levels", {})
        if selected_tech:
            note_parts.append("本次采用的科技\n" + "\n".join(f"• {self.dataset.label(identifier)}：{level} 级" for identifier, level in selected_tech.items()))
        self._set_text(self.result_notes, "\n\n".join(note_parts))

    def _render_ship_construction(self, result, ship_records, fleet, options):
        """Keep one-off fleet materials separate from all population rates."""
        targets = {str(item["resource_id"]): item for item in self._result_records(result, "ship_material_targets")}
        kinds = {"production": "本地生产", "external": "外部供给", "manual_supply": "手动补给", "unavailable": "来源待确认"}

        def source_note(resource):
            target = targets.get(resource, {})
            parts = [kinds.get(target.get("source_kind"), "基础造船材料")]
            if target.get("building_id"):
                parts.append(self.dataset.label(target["building_id"]))
            if target.get("note"):
                parts.append(str(target["note"]))
            if not options.get("include_ship_production", True):
                parts.append("产业配套未计入")
            return "；".join(parts)

        rows = []
        for ship in ship_records:
            identifier = str(first(ship, "ship_id", "id", default=""))
            count = ship.get("count", fleet.get(identifier))
            singles = {str(item["resource_id"]): item.get("amount")
                       for item in self._result_records(ship, "per_ship_construction_costs")}
            group = self._result_records(ship, "construction_costs")
            for item in group:
                resource = str(item["resource_id"])
                rows.append((self.dataset.label(identifier), count, self.dataset.label(resource),
                             singles.get(resource), item.get("amount"), source_note(resource)))
            if not group and ("construction_costs" not in ship or not ship.get("ship_construction_complete", True)):
                rows.append((self.dataset.label(identifier), count, "造船材料待确认", None, None,
                             "未返回造船材料，请重新计算并查看数据提示。"))
        for item in self._result_records(result, "ship_construction_costs"):
            resource = str(item["resource_id"])
            rows.append(("舰队合计", sum(fleet.values()), self.dataset.label(resource), None,
                         item.get("amount"), source_note(resource)))
        self._set_result_table("ship_costs", "造船材料", rows)
        if targets:
            self.export_tables.append(("造船配套目标", ["材料", "一次性造船用量", "来源", "成品产业", "最低成品建筑数", "满产最低目标 / 分钟", "说明"], [
                (self.dataset.label(resource), item.get("amount"), kinds.get(item.get("source_kind"), item.get("source_kind")),
                 self.dataset.label(item.get("building_id")) if item.get("building_id") else "—",
                 item.get("minimum_buildings"), item.get("production_floor_per_minute"), item.get("note", ""))
                for resource, item in targets.items()]))

    def _set_result_table(self, key: str, title: str, rows: list[tuple]):
        table = self.result_tables[key]
        table.populate(rows)
        self.export_tables.append((title, [column[1] for column in table.spec], rows))

    def _supply_plan_detail(self, plan):
        cooldown = plan.get("cooldown_seconds")
        lines = [str(plan.get("name", plan.get("route_id", "手动补给"))),
                 "每次投入：" + self.dataset.pairs_text(plan.get("inputs_per_operation", {})),
                 "每次获得：" + self.dataset.pairs_text(plan.get("outputs_per_operation", {})),
                 f"满足需求需执行：{display(plan.get('required_operations_per_minute'))} 次 / 游戏分钟",
                 f"受冷却限制可执行：{display(plan.get('operations_per_minute'))} 次 / 游戏分钟",
                 "实际投入 / 游戏分钟：" + self.dataset.pairs_text(plan.get("inputs_per_minute", {})),
                 "可获得 / 游戏分钟：" + self.dataset.pairs_text(plan.get("outputs_per_minute", {})),
                 "剩余缺口 / 游戏分钟：" + self.dataset.pairs_text(plan.get("remaining_external_per_minute", {})),
                 f"事件冷却：{display(cooldown)} 游戏秒" if cooldown is not None else "事件冷却：未确认"]
        if plan.get("cooldown_group_id"):
            lines.append("同一事件的不同选项共用冷却，按需求比例分配次数；不能通过多建建筑增加该事件的供给量。")
        if plan.get("note"):
            lines.append(str(plan["note"]))
        return "\n".join(lines)

    def _show_supply_detail(self, event):
        node = self.result_tables["base"].tree.identify_row(event.y)
        detail = getattr(self, "supply_details_by_node", {}).get(node)
        if detail:
            self._text_window("手动补给 · 供给与剩余缺口", detail)
            return "break"
        return None

    def _production_memberships(self, item):
        recipe = self.dataset.by_id.get(str(first(item, "recipe_id", "recipe", default="")), {})
        building_id = first(item, "building_id", "building", default=recipe.get("building_id"))
        building = self.dataset.by_id.get(str(building_id), {})
        for source in (item, recipe, building):
            categories = source.get("menu_categories")
            if isinstance(categories, list) and categories:
                return categories
        return []

    def _show_production_detail(self, entry):
        values = entry["values"]
        names = [str(category["name"]) for category in entry["categories"]]
        lines = ["主类别：" + names[0]]
        if entry.get("chain"):
            chain = entry["chain"]
            lines.insert(0, f"所属生产链：{chain.get('resource_name', chain.get('resource_id'))}\n最终需求：{display(chain.get('per_minute'))} / 每游戏分钟")
        if len(names) > 1:
            lines.append("其他菜单归属：" + "、".join(names[1:]) + "（本方案仅计一次）")
        lines.extend(f"{column[1]}\n{display(value)}" for column, value in zip(self.result_tables["production"].spec, values))
        record = entry.get("record", {})
        if record.get("outputs"):
            lines.append("全部产出 / 每游戏分钟\n" + self.dataset.pairs_text(record["outputs"]))
        if record.get("workers"):
            lines.append("每座建筑的工人配额\n" + self.dataset.pairs_text(record["workers"]))
        if isinstance(record.get("utilization"), (int, float)):
            lines.append("实际生产负荷\n" + display(record["utilization"] * 100) + "%")
        self._text_window(str(values[0]) + " · 生产线明细", "\n\n".join(lines))

    def _choose_import(self):
        if self.busy:
            return
        initial = self.settings.get("game_dir", str(BASE_DIR.parent))
        directory = filedialog.askdirectory(title="选择包含 CorsairCove.exe 的游戏安装目录", initialdir=initial, mustexist=True, parent=self)
        if directory:
            self._start_import(directory)

    def _start_import(self, directory: str):
        self.busy = True
        self.busy_kind = "import"
        self.import_button.configure(state="disabled")
        self.calculate_button.configure(state="disabled")
        self.progress.pack(side="right", padx=20)
        self.progress.start(14)
        self.status.set("正在读取本地游戏数据，请稍候……")

        def worker():
            try:
                data = import_dataset(directory, lambda message, *_args: self.event_queue.put(("progress", str(message))))
                atomic_json(CACHE_PATH, data)
                self.event_queue.put(("import_success", (directory, data)))
            except Exception as error:
                self.event_queue.put(("import_error", str(error)))
        threading.Thread(target=worker, name="game-data-import", daemon=True).start()

    def _check_source_version(self):
        fingerprint = self.dataset.meta.get("source_fingerprint", {})
        if not isinstance(fingerprint, dict) or not fingerprint.get("digest"):
            return
        expected = fingerprint["digest"]
        game_dir = self.settings.get("game_dir") or self.dataset.meta.get("game_dir")
        if not game_dir:
            return

        def worker():
            try:
                if not Path(game_dir).is_dir():
                    self.event_queue.put(("source_check", (expected, "offline", "源游戏目录当前不可访问；可继续使用本地数据。")))
                    return
                module = importlib.import_module("data_import")
                fingerprinter = getattr(module, "fingerprint_game", None)
                if not callable(fingerprinter):
                    return
                current = fingerprinter(game_dir)
                changed = not isinstance(current, dict) or current.get("digest") != expected
                message = "检测到游戏源文件变化，请重新读取游戏目录。" if changed else "游戏源文件指纹与缓存一致。"
                self.event_queue.put(("source_check", (expected, "changed" if changed else "same", message)))
            except Exception as error:
                self.event_queue.put(("source_check", (expected, "offline", f"未能核对游戏源文件，可继续使用本地数据：{error}")))
        threading.Thread(target=worker, name="source-version-check", daemon=True).start()

    def _drain_queue(self):
        try:
            while True:
                kind, value = self.event_queue.get_nowait()
                if kind == "progress":
                    self.status.set(value)
                elif kind == "source_check":
                    expected, state, message = value
                    current_fingerprint = self.dataset.meta.get("source_fingerprint", {})
                    if not isinstance(current_fingerprint, dict) or current_fingerprint.get("digest") != expected:
                        continue
                    if state == "changed":
                        self.source_label.configure(text="数据更新提醒：检测到游戏源文件变化，请点击右侧重新读取。", foreground=COLORS["warn"])
                    if not self.busy:
                        self.status.set(message)
                elif kind in {"import_success", "import_error", "calculation_success", "calculation_error"}:
                    self.busy = False
                    self.busy_kind = ""
                    self.progress.stop()
                    self.progress.pack_forget()
                    self.import_button.configure(state="normal")
                    self.calculate_button.configure(state="normal")
                    if kind == "import_success":
                        directory, data = value
                        self.loaded_cache_path = CACHE_PATH
                        self._accept_dataset(data)
                        self.settings["game_dir"] = directory
                        self._save_settings()
                        self.status.set("游戏数据已更新并保存到本地。查询与计算可离线使用。")
                    elif kind == "import_error":
                        self.status.set("读取失败，原有数据缓存仍保留。")
                        messagebox.showerror("读取游戏数据失败", f"{value}\n\n原有缓存未被替换。请核对目录、游戏更新是否完成，以及读取器是否支持当前数据格式。", parent=self)
                    elif kind == "calculation_success":
                        self.result, snapshot_fleet, snapshot_options, snapshot_scope = value
                        self._render_result(self.result, snapshot_fleet, snapshot_options, snapshot_scope)
                        self._save_settings()
                        self.status.set("计算完成。请同时查看“计算口径与提示”。")
                        try:
                            current_fleet, current_scope = self._calculation_selection()
                            changed = self._calculation_options() != snapshot_options or current_fleet != snapshot_fleet or current_scope != snapshot_scope
                        except ValueError:
                            changed = True
                        if changed:
                            self._mark_result_stale()
                    else:
                        self.status.set("计算未完成，请检查输入或数据。")
                        messagebox.showerror("无法完成计算", value, parent=self)
        except queue.Empty:
            pass
        except Exception as error:
            self.report_callback_exception(type(error), error, error.__traceback__)
        if self.winfo_exists():
            self.after(150, self._drain_queue)

    def _fleet_document(self) -> dict:
        return {"format": "corsair-cove-fleet", "version": 1, "fleet": self.fleet, "options": self._calculation_options(), "data_source": self.dataset.meta}

    def _save_fleet(self):
        try:
            document = self._fleet_document()
        except ValueError as error:
            messagebox.showerror("设置无效", str(error), parent=self)
            return
        path = filedialog.asksaveasfilename(title="保存舰队配置", defaultextension=".json", initialfile="我的舰队.json", filetypes=[("舰队配置", "*.json")], parent=self)
        if path:
            try:
                atomic_json(Path(path), document)
                self.status.set(f"舰队配置已保存：{path}")
            except OSError as error:
                messagebox.showerror("保存失败", str(error), parent=self)

    def _load_fleet(self):
        path = filedialog.askopenfilename(title="载入舰队配置", filetypes=[("舰队配置", "*.json")], parent=self)
        if not path:
            return
        try:
            document = read_json(Path(path))
            if not isinstance(document, dict) or document.get("format") != "corsair-cove-fleet" or not isinstance(document.get("fleet"), dict):
                raise ValueError("这不是有效的舰队配置文件。")
            parsed = {}
            for identifier, quantity in document["fleet"].items():
                if isinstance(quantity, bool) or not isinstance(quantity, int) or not 0 <= quantity <= 1000000:
                    raise ValueError(f"舰船 {identifier} 的数量无效。")
                parsed[str(identifier)] = quantity
            options = document.get("options", {})
            if not isinstance(options, dict):
                raise ValueError("配置中的生产设置格式无效。")
            include_ship_production = options.get("include_ship_production", True)
            if type(include_ship_production) is not bool:
                raise ValueError("配置中的造船配套选项必须为 true 或 false。")
            efficiency = float(options.get("efficiency", 1))
            if not math.isfinite(efficiency) or not 0 < efficiency <= 100:
                raise ValueError("配置中的效率值无效。")
            choices = options.get("recipe_choices", {})
            external = options.get("external_resources", [])
            supply_choices = options.get("supply_choices", {})
            technologies = options.get("tech_levels", {})
            unlocked = options.get("unlocked_buildings")
            if unlocked is not None and (not isinstance(unlocked, list) or any(not isinstance(key, str) for key in unlocked)):
                raise ValueError("建筑解锁状态格式无效。")
            if not isinstance(choices, dict) or not isinstance(external, list) or any(not isinstance(item, str) for item in external):
                raise ValueError("配方或外部供给设置格式无效。")
            if not isinstance(supply_choices, dict) or any(not isinstance(key, str) or not isinstance(value, str) for key, value in supply_choices.items()):
                raise ValueError("手动补给途径设置格式无效。")
            if not isinstance(technologies, dict) or any(isinstance(level, bool) or not isinstance(level, int) or level < 0 for level in technologies.values()):
                raise ValueError("科技等级设置格式无效。")
            self.fleet = parsed
            self.efficiency.set(display(efficiency * 100).replace(",", ""))
            self.include_ship_production.set(include_ship_production)
            self.recipe_choices = choices
            self.external_resources = set(external)
            self.supply_choices = dict(supply_choices)
            self.tech_levels = {str(identifier): level for identifier, level in technologies.items() if level > 0}
            self.unlocked_buildings = None if unlocked is None else set(unlocked)
            self.route_recommendations = []
            self._refresh_tech_button()
            self._refresh_ships()
            self._mark_result_stale()
            unknown = [identifier for identifier in parsed if identifier not in self.ship_rows and parsed[identifier] > 0]
            self.status.set(f"已载入舰队：{Path(path).name}")
            if unknown:
                messagebox.showwarning("部分舰船未找到", "当前数据中找不到以下舰船，配置已保留；请更新游戏数据后再计算。\n\n" + "\n".join(unknown), parent=self)
        except (OSError, ValueError, TypeError) as error:
            messagebox.showerror("载入失败", str(error), parent=self)

    def _export_csv(self):
        if not self.result:
            messagebox.showinfo("没有计算结果", "请先计算舰队供给。", parent=self)
            return
        path = filedialog.asksaveasfilename(title="导出计算结果", defaultextension=".csv", initialfile="舰队供给与产业规划.csv", filetypes=[("CSV 表格", "*.csv")], parent=self)
        if not path:
            return
        try:
            with Path(path).open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow([APP_NAME, "计算结果"])
                writer.writerow(["程序版本", APP_VERSION])
                writer.writerow(["计算方式", "按需求物品分别展开生产链，链内建筑向上取整后汇总"])
                writer.writerow([self.result_summary_base])
                writer.writerow(["计算范围", self.result_scope])
                writer.writerow(["基础生产效率", self.result_options.get("efficiency", 1) * 100, "%"])
                writer.writerow(["造船配套产业", "计入：每种成品至少 1 座满产及上游供料" if self.result_options.get("include_ship_production", True) else "不计入；仍统计一次性造船材料"])
                writer.writerow(["造船材料口径", "一次性基础造船材料，未计造船建筑减免；不设定备料时长"])
                writer.writerow(["数据读取时间", self.result_data_meta.get("imported_at", "")])
                if self.result_is_stale:
                    writer.writerow(["提示", "当前输入或数据已改变；本文件导出的是上次完成计算的结果及其配置。"])
                writer.writerow(["实际计算舰队", "数量", "内部编号"])
                ship_labels = {str(first(item, "id", "ship_id", default="")): first(item, "name", default="") for item in self.result.get("ships", []) if isinstance(item, dict)}
                for identifier, quantity in self.result_fleet.items():
                    writer.writerow([ship_labels.get(identifier) or self.dataset.label(identifier), quantity, identifier])
                writer.writerow(["科技", "等级", "内部编号"])
                for identifier, level in self.result_options.get("tech_levels", {}).items():
                    writer.writerow([self.dataset.label(identifier), level, identifier])
                writer.writerow(["指定配方：资源", "配方", "资源编号", "配方编号"])
                for identifier, recipe in self.result_options.get("recipe_choices", {}).items():
                    writer.writerow([self.dataset.label(identifier), self.dataset.label(recipe), identifier, recipe])
                writer.writerow(["设为外部供给的资源", "内部编号"])
                for identifier in self.result_options.get("external_resources", []):
                    writer.writerow([self.dataset.label(identifier), identifier])
                writer.writerow(["手动补给：资源", "途径", "资源编号", "途径编号"])
                supply_names = {row["id"]: row.get("name", row["id"]) for row in self.dataset.raw.get("supply_routes", [])}
                for identifier, route in self.result_options.get("supply_choices", {}).items():
                    writer.writerow([self.dataset.label(identifier), supply_names.get(route, route), identifier, route])
                writer.writerow([])
                for title, headers, rows in self.export_tables:
                    writer.writerow([title])
                    writer.writerow(headers)
                    for row in rows:
                        writer.writerow([display(value, "") if not isinstance(value, (int, float)) else value for value in row])
                    writer.writerow([])
                writer.writerow(["计算口径与提示"])
                writer.writerow([self.result_notes.get("1.0", "end").strip()])
            self.status.set(f"CSV 已导出：{path}")
        except OSError as error:
            messagebox.showerror("导出失败", str(error), parent=self)

    def _show_dataset_raw(self):
        if not self.dataset.loaded:
            messagebox.showinfo("尚无数据", "请先读取游戏目录。", parent=self)
            return
        self._text_window("完整数据 JSON", json.dumps(self.dataset.raw, ensure_ascii=False, indent=2), mono=True)

    def _show_result_raw(self):
        if not self.result:
            messagebox.showinfo("没有计算结果", "请先计算舰队供给。", parent=self)
            return
        snapshot = {"scope": self.result_scope, "fleet": self.result_fleet, "options": self.result_options, "data_source": self.result_data_meta, "result": self.result}
        self._text_window("完整计算结果 JSON", json.dumps(snapshot, ensure_ascii=False, indent=2), mono=True)

    def _text_window(self, title, text, *, mono=False):
        window = tk.Toplevel(self)
        window.title(title)
        window.geometry("850x720")
        window.transient(self)
        container = ttk.Frame(window, padding=16)
        container.pack(fill="both", expand=True)
        widget = self._text(container, mono=mono)
        self._set_text(widget, text)
        ttk.Button(container, text="关闭", command=window.destroy).pack(anchor="e", pady=(12, 0))

    def _open_data_dir(self):
        try:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            if hasattr(os, "startfile"):
                os.startfile(str(DATA_DIR))
            else:
                self._text_window("数据目录", str(DATA_DIR))
        except OSError as error:
            messagebox.showerror("无法打开目录", str(error), parent=self)

    def _save_settings(self):
        self.settings.update({"fleet": self.fleet, "recipe_choices": self.recipe_choices, "external_resources": sorted(self.external_resources), "supply_choices": self.supply_choices, "tech_levels": self.tech_levels, "unlocked_buildings": None if self.unlocked_buildings is None else sorted(self.unlocked_buildings), "include_ship_production": self.include_ship_production.get()})
        try:
            value = float(self.efficiency.get())
            if math.isfinite(value) and value > 0:
                self.settings["efficiency_percent"] = value
        except ValueError:
            pass
        try:
            atomic_json(SETTINGS_PATH, self.settings)
        except OSError as error:
            self.status.set(f"设置未能保存：{error}")

    def _close(self):
        if self.busy:
            messagebox.showinfo("当前任务尚未完成", "正在计算舰队供给，请等待计算完成后再关闭程序。" if self.busy_kind == "calculate" else "请等待当前数据读取完成后再关闭程序。", parent=self)
            return
        self._save_settings()
        self.destroy()

    def report_callback_exception(self, exception, value, traceback):
        import traceback as traceback_module
        detail = "".join(traceback_module.format_exception(exception, value, traceback))
        log_path = DATA_DIR / "error.log"
        try:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            with log_path.open("a", encoding="utf-8") as handle:
                handle.write(detail + "\n")
            suffix = f"\n\n详细记录：{log_path}"
        except OSError:
            suffix = ""
        if hasattr(self, "status"):
            self.status.set("本次操作未完成。")
        messagebox.showerror("程序遇到问题", f"{value}{suffix}", parent=self)


def main():
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (ImportError, AttributeError, OSError):
            pass
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
