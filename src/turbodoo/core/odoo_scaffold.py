# SPDX-License-Identifier: GPL-3.0-or-later
"""A new Odoo module, as ordinary source files: the text of each file, decided only by what the developer chose.

``module_files(spec)`` returns the same files, in the same order, for the same ``ModuleSpec``: no clock, no
user name, no environment. Nothing here touches the disk (``turbodoo.services.scaffold`` writes them).

What differs between the series, as found in Odoo's own addons:

- **19.0:** access rights are ``ir.model.access`` records: ``security/ir.model.access.csv`` with one 0/1
  column per operation, listed first in the manifest's data.
- **20.0:** ``ir.model.access`` is gone; access is an ``ir.access`` record (``security/ir.access.csv``) with
  an ``operation`` subset of ``crud`` and an optional domain, listed after the views.
- Both: ``<list>`` views (``<tree>`` is no longer a view type), ``view_mode`` ``list,form``, filters for the
  search view, the version as ``<series>.x.y.z``.
"""

from __future__ import annotations

import csv
import io
import keyword
import re
from dataclasses import dataclass, field
from xml.sax.saxutils import escape, quoteattr

SERIES = ("19.0", "20.0")
LICENSE = "LGPL-3"

_NAME = re.compile(r"[a-z][a-z0-9_]*\Z")
_MODEL_PART = re.compile(r"[a-z][a-z0-9_]*\Z")
_MAX_TABLE = 63  # PostgreSQL's identifier limit: the model's table is its name with dots as underscores


class SpecProblem(ValueError):
    """What the developer chose cannot make a module; the message says why."""


@dataclass(frozen=True)
class ModuleSpec:
    name: str  # technical name: the folder, and what -i / depends name
    title: str  # the manifest's 'name'
    series: str = SERIES[0]
    depends: tuple[str, ...] = ("base",)
    model: str = ""  # an initial model's _name ("library.book"), or none
    model_title: str = ""  # its _description (empty: from the name)
    views: bool = True  # list, form and search views, an action and menus for the model
    author: str = ""  # Odoo warns without one


@dataclass(frozen=True)
class GeneratedFile:
    path: str  # relative to the addons folder, with "/": "<module>/models/library_book.py"
    text: str = field(repr=False)


def parse_depends(text: str) -> tuple[str, ...]:
    """Module names separated by commas or spaces, in order, each once ("base" when none)."""
    names = [n for n in re.split(r"[\s,]+", text.strip()) if n]
    return tuple(dict.fromkeys(names)) or ("base",)


def module_problem(name: str) -> str | None:
    if not name:
        return "Type the module's technical name."
    if not _NAME.match(name):
        return f"{name!r}: a technical name is lowercase letters, digits and _, starting with a letter."
    if keyword.iskeyword(name) or name in ("odoo", "openerp"):
        return f"{name!r} cannot be a module name: Python or Odoo uses it."
    return None


def model_problem(model: str) -> str | None:
    parts = model.split(".")
    if len(parts) < 2 or not all(_MODEL_PART.match(p) for p in parts):
        return (f"{model!r}: a model name is dotted lowercase words (library.book), "
                "each of letters, digits and _, starting with a letter.")
    if len(model) > _MAX_TABLE:
        return f"{model!r} is longer than {_MAX_TABLE} characters: its table name would be cut."
    return None


def check(spec: ModuleSpec) -> None:
    """Raise ``SpecProblem`` with the first thing that cannot be generated."""
    problem = module_problem(spec.name)
    if problem is None and spec.series not in SERIES:
        problem = f"Odoo {spec.series} is not one of {', '.join(SERIES)}."
    if problem is None and not spec.title.strip():
        problem = "Type the module's display name."
    if problem is None and not spec.author.strip():
        problem = "Type the author (Odoo warns about a manifest without one)."
    if problem is None:
        problem = next((f"Dependency {p}" for d in spec.depends if (p := module_problem(d))), None)
    if problem is None and spec.name in spec.depends:
        problem = f"{spec.name} cannot depend on itself."
    if problem is None and spec.model:
        problem = model_problem(spec.model)
    for text in (spec.title, spec.model_title, spec.author):
        if problem is None and any(c in text for c in "\r\n\0"):
            problem = "Names and descriptions are one line."
    if problem:
        raise SpecProblem(problem)


def class_name(model: str) -> str:
    """``library.book`` -> ``LibraryBook``."""
    return "".join(word.capitalize() for part in model.split(".") for word in part.split("_"))


def model_title(spec: ModuleSpec) -> str:
    return spec.model_title.strip() or " ".join(w.capitalize() for w in re.split(r"[._]", spec.model) if w)


def _py(text: str) -> str:
    """A Python string literal, in Odoo's usual single quotes when the text allows it."""
    return repr(text)


def _attr(text: str) -> str:
    return quoteattr(text)


def module_files(spec: ModuleSpec) -> list[GeneratedFile]:
    """The module's files, sorted by path. ``check(spec)`` first: a bad spec raises ``SpecProblem``."""
    check(spec)
    name, files = spec.name, {}
    stem = spec.model.replace(".", "_") if spec.model else ""
    data: list[str] = []
    files["__init__.py"] = "from . import models\n"
    files["models/__init__.py"] = f"from . import {stem}\n" if stem else ""
    if spec.model:
        files[f"models/{stem}.py"] = _model_py(spec)
        access = ACCESS_FILE[spec.series]
        files[access] = _access_csv(spec)
        views = f"views/{stem}_views.xml" if spec.views else None
        if views:
            files[views] = _views_xml(spec)
        # 19: access rights first, as Odoo 19's addons list them; 20: after the views, as Odoo 20's do
        data = [access, views] if spec.series == "19.0" else [views, access]
        data = [d for d in data if d]
    files["__manifest__.py"] = _manifest(spec, data)
    return [GeneratedFile(f"{name}/{path}", text) for path, text in sorted(files.items())]


def _manifest(spec: ModuleSpec, data: list[str]) -> str:
    lines = ["{",
             f"    'name': {_py(spec.title.strip())},",
             f"    'version': '{spec.series}.1.0.0',"]
    lines.append(f"    'depends': [{', '.join(_py(d) for d in spec.depends)}],")
    if data:
        lines += ["    'data': [", *(f"        {_py(d)}," for d in data), "    ],"]
    if spec.model and spec.views:
        lines.append("    'application': True,")
    lines += [f"    'author': {_py(spec.author.strip())},",
              f"    'license': '{LICENSE}',", "}"]
    return "\n".join(lines) + "\n"


def _model_py(spec: ModuleSpec) -> str:
    return model_py(spec.model, model_title(spec))


def model_py(model: str, title: str) -> str:
    """A new model's file: ``_name``, ``_description``, a name and an active flag."""
    return (
        "from odoo import fields, models\n"
        "\n\n"
        f"class {class_name(model)}(models.Model):\n"
        f"    _name = {_py(model)}\n"
        f"    _description = {_py(title)}\n"
        "\n"
        "    name = fields.Char(required=True)\n"
        "    active = fields.Boolean(default=True)\n"
    )


def _csv(rows: list[list[str]]) -> str:
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows(rows)
    return out.getvalue()


ACCESS_FILE = {"19.0": "security/ir.model.access.csv", "20.0": "security/ir.access.csv"}


def access_rows(model: str, series: str) -> tuple[list[str], list[str]]:
    """The access file's header for ``series`` and the row giving internal users CRUD on ``model``."""
    stem = model.replace(".", "_")
    if series == "19.0":
        return (["id", "name", "model_id:id", "group_id:id", "perm_read", "perm_write", "perm_create",
                 "perm_unlink"],
                [f"access_{stem}_user", f"{model}.user", f"model_{stem}", "base.group_user", "1", "1", "1", "1"])
    return (["id", "name", "model_id", "group_id/id", "operation", "domain"],
            [f"access_{stem}_user", f"{model}: internal users", model, "base.group_user", "crud", ""])


def _access_csv(spec: ModuleSpec) -> str:
    return _csv(list(access_rows(spec.model, spec.series)))


def _views_xml(spec: ModuleSpec) -> str:
    return views_xml(spec.model, model_title(spec), root_menu=("menu_root", spec.title.strip()), parent="menu_root")


def views_xml(model: str, title: str, *, root_menu: tuple[str, str] | None = None, parent: str | None = None) -> str:
    """List, form and search views of ``model``, its window action and its menu: under ``parent`` (a menu's
    XML id) when given, defining ``root_menu`` (id, name) first when given; a top-level menu otherwise."""
    stem = model.replace(".", "_")
    record = f"""    <record id="view_{stem}_{{kind}}" model="ir.ui.view">
        <field name="name">{escape(model)}.{{kind}}</field>
        <field name="model">{escape(model)}</field>
        <field name="arch" type="xml">
{{arch}}
        </field>
    </record>
"""
    arches = {
        "list": f"""            <list string={_attr(title)}>
                <field name="name"/>
            </list>""",
        "form": f"""            <form string={_attr(title)}>
                <sheet>
                    <group>
                        <field name="name"/>
                        <field name="active" invisible="1"/>
                    </group>
                </sheet>
            </form>""",
        "search": f"""            <search string={_attr(title)}>
                <field name="name"/>
                <filter string="Archived" name="inactive" domain="[('active', '=', False)]"/>
            </search>""",
    }
    views = "\n".join(record.format(kind=kind, arch=arch) for kind, arch in arches.items())
    menus = [f"    <menuitem id={_attr(root_menu[0])} name={_attr(root_menu[1])}/>"] if root_menu else []
    under = f" parent={_attr(parent)}" if parent else ""
    menus.append(f"    <menuitem id=\"menu_{stem}\" name={_attr(title)}{under} action=\"action_{stem}\"/>")
    menu_text = "\n".join(menus)
    return f"""<?xml version="1.0" encoding="utf-8"?>
<odoo>
{views}
    <record id="action_{stem}" model="ir.actions.act_window">
        <field name="name">{escape(title)}</field>
        <field name="res_model">{escape(model)}</field>
        <field name="view_mode">list,form</field>
    </record>

{menu_text}
</odoo>
"""
