# The Odoo shell's assistant: models and fields at hand

Status: **accepted** (#59), for 0.3.1; built in the step that follows it (section 10). It is the first step of the assistant that
[console.md](console.md), section 11, announces: the step that needs no new channel to the shell and no TurboFrame
change.

## 1. Purpose

In an Odoo shell the questions are often small: what was the field of the customer on a sale order, `partner_id`
or `partner_invoice_id`? Is `state` a selection, and with which values? How does one get from a move line to the
country of its partner? Today the answer means leaving the shell for the source, the web client or `fields_get`.

The assistant answers them **without leaving the shell**: a picker of models and fields, fed by what Turbodoo already
knows, that writes the chosen name at the shell's prompt. It writes; it never runs. The user reads the line and
presses Enter, or not.

It is **deterministic**: the same choices write the same text, from the source's declarations or the instance's
answers. No model of language, no guess: what is not known is said, never invented.

## 2. What it does

**Edit > Insert model or field...** (section 5) opens the picker on the active Odoo shell window:

1. **Models**: every model known for this shell (section 3), filtered as one types: technical name, description, and
   the module that defines it. A model is chosen with Enter.
2. **Fields** of that model: name, type, label, comodel for relations, required, readonly, stored or computed, the
   selection's values, and where it is declared (addon, file, line) when the source says it. Enter on a relational
   field **goes into its comodel**, so a path is built a step at a time: `partner_id.country_id.code`. Backspace on an
   empty filter goes back one step.
3. **What to write**, chosen from the picker's buttons, for the model or the path built:

| Button | Writes, for `sale.order` and the path `partner_id.country_id` |
|---|---|
| **Name** | `country_id` (the last field) |
| **Path** | `partner_id.country_id` |
| **Env model** | `env['sale.order']` |
| **Model name** | `'sale.order'` |
| **Value** (on a selection field) | the chosen value, quoted: `'draft'` |

The text goes to the shell **as a paste without a line break** (TurboFrame's `send_paste`): it lands at the prompt
where the cursor is, nothing runs, and the console's paste confirmation is not needed because nothing presses Enter.
The keyboard then goes back to the shell.

What it does not do in this step: write whole statements (`search`, `write`...), domains, or anything with a line
break; read records; run code. Those are the later steps of section 8.

## 3. Where the models and fields come from

From what Turbodoo already reads, in this order, and the picker says which one it shows:

| Shell | Source | Module |
|---|---|---|
| **Instances > Odoo shell** | the instance's **JSON-2 route**, when it has one: `ir.model` and `fields_get`, as Window > Odoo models reads them when Odoo models source... (Ctrl+E) names an instance | `services/livemodels.py`, `core/livemodels.py` |
| either, without a JSON-2 route | the **open folder's addons**, read from their source, as the Models window | `services/models.py`, `core/models.py` |

- The instance's answer is the truth of that database: installed modules only, fields of addons outside the folder
  included, fields the route's user may not read marked as such (`DENIED`), never shown as missing.
- The folder's index is offered too when an instance is the source, as the other source (the picker's **Source** button): what the code declares, with
  file and line, even for a module not installed or not upgraded.
- Fields are read **one model at a time**, when the picker opens it, as the Models window does: never all of them at
  once. What is read is kept while the shell window lives, and **Reload** reads again.
- Nothing comes from the shell itself: Turbodoo does not type `fields_get` into the user's shell or parse its screen
  (console.md, section 11: that needs its own channel, which is the notebook's step).

A Run > Odoo shell on a local checkout has no instance route: the folder's index is its source. When the folder has no
addons either, the picker says so and offers nothing.

## 4. Safety

- It only **reads** metadata, through routes and credentials the user already set up for this instance; a route's
  user sees what Odoo lets it see.
- It **writes text at a prompt**, without Enter. What runs is what the user then sends.
- Names and values come from Odoo or from the source and are written as Python literals (`repr` of a string), so a
  label or a selection value with quotes cannot break the line or add code.
- It offers nothing a closed or ended shell could receive.

## 5. Keys and menus

While a console has the keyboard every key is the shell's but Ctrl+] (console.md, section 5), so the assistant is
reached from the desktop:

- **Edit > Insert model or field...**, offered where the console is (section 6). The menus of TurboFrame's desktop
  are fixed when it starts, so a **Shell** menu that appears only with a shell active would need TurboFrame first:
  the command sits in Edit, next to Complete, and without a shell window it says how to open one. The later steps'
  items join it there, or in a Shell menu once TurboFrame can show one.
- **Edit > Complete** (Ctrl+Space, or Ctrl+N where the terminal does not pass Ctrl+Space on) already completes a name
  in the editor; on an Odoo shell window it opens this picker. The habit is Ctrl+] then Ctrl+Space.
- The window's status line says it: "Ctrl+] back to the desktop, then Ctrl+Space models and fields".
- Once written, or cancelled, the keyboard is the shell's again, as if its console had been clicked.

A key that reaches the picker without Ctrl+] would need TurboFrame to let an application reserve a second key in
the console. It is not asked for this step; if the habit proves awkward it can be proposed to TurboFrame then.

## 6. Web mode

The same as the console (console.md, section 7): offered, with the same rules. The picker is a dialog.

## 7. Tests

Small and quick, as the VM needs:

- **Pure**: building a path through relations, what each button writes (quoting included), the source chosen for each
  kind of shell, `DENIED` and `SOURCE_ONLY` fields shown and not hidden.
- **TUI**, with TurboFrame's testing helpers and a fake console session: the menu shown only with a shell active, the
  picker writes through `send_paste` without a line break, the keyboard goes back to the shell, an ended shell gets
  nothing.
- No Odoo and no PostgreSQL in these tests: the instance's answers are recorded fixtures, as for the Odoo models window's tests.

The manual check is the owner's, on a real shell. The wiki's Odoo-Shell page gets a section and a picture (made by
`tools/wiki_shots.py` on the synthetic addons).

## 8. After this step

Each needs its own design and the owner's OK; they are written here so this step does not close the way to them.

1. **Read-only recipes**: fixed templates with typed parameters picked the same way (model, path, values): search and
   read, count and group by, `env.ref('module.xml_id')`, one record's fields, a user's groups and access, a module's
   state. They write one statement. Statements over several lines need the shell to accept a bracketed paste
   (IPython does, the plain Python shell does not): to be checked before.
2. **Domains from OQL**: once Turbodoo has its own OQL (the next milestone), a `WHERE` typed in OQL becomes the
   domain of a recipe: `state = 'draft' AND partner_id.country_id.code = 'SR'`.
3. **Writes, in two steps**: first the count of what a `write`, `create`, `unlink` or method call (`action_confirm`)
   would touch, then the statement; `env.cr.commit()` only when the user asks for it.
4. **Odoo administration**: users and passwords, `ir.config_parameter`, running a scheduled action, recomputing a
   stored field, sequences, installing or upgrading a module.
5. **The notebook** (console.md, section 11), with its own channel to its own shell.

## 9. Decisions for the owner

1. The menu's name and place (**Shell**, shown with a shell active), and Edit > Complete (Ctrl+Space) opening the
   picker on a shell window.
2. The order of sources: the instance's JSON-2 route first, the folder's source second, both offered (the picker's Source button).
3. The version: 0.3.1, as agreed, rather than 0.4.0 (it adds a command, which a minor version usually carries).

The owner merged the proposal (#59) and asked for it to be built; it is built as proposed, except the menu (section
5: in Edit, since a menu that comes and goes needs TurboFrame) and the sources (one at a time, with a Source button,
rather than tabs).

## 10. What is built

- `turbodoo.core.shellpicks`: the rows of each source and what each button writes (standard library only).
- `turbodoo.tui.shell_assist`: the catalogue of one shell window, the picker, and Edit > Insert model or field...
- The folder's source now reads a Selection's values when they are written as a literal, with the extensions'
  `selection_add`; an instance's are read from `fields_get` (`selection`).
- Tests: `tests/test_shellpicks.py` (pure) and `tests/test_shell_assist.py` (the picker on a fake odoo-bin, and an
  instance through the fake JSON-2 server).
