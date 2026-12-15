# Unreleased

Notes for the next version, not released yet. When it is released, this text becomes
`releases/<version>.md` and this file starts again empty.

## What it brings

- **Controllers and OWL components, with a preview**: File > Add controller writes `controllers/<name>.py`
  with an `http.Controller` and one route (path, `type` `http` or `jsonrpc`, `auth` `user`, `public` or `none`,
  methods, `readonly`), its import and `from . import controllers`; File > Add OWL component writes the
  component's script, QWeb template and optional style under `static/src`, lists them in the manifest's
  `assets` (`web.assets_backend` by default) and, as a client action, registers it with an
  `ir.actions.client` and a menu. Odoo 19 components use `static props`, Odoo 20 ones `useProps` (Owl 3). Both
  are also in the Explorer's local menu on a module, show the diff first and write only files still as
  previewed.
