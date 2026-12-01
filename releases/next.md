# Unreleased

Notes for the next version, not released yet. When it is released, they move to `releases/<version>.md`.

- **Live models** (#36): Window > Odoo models can read the models of a running instance through its JSON-2
  route (Ctrl+E, or Window > Odoo models source): `ir.model` with the installed modules that own each
  model, and a model's fields (`fields_get`) only when it is unfolded. Alone, the instance's models are
  listed by module; compared with the open folder, each model and field present only in the source (its
  module not installed, or not upgraded) or only in the instance is marked, and what the instance refused
  to say is marked denied, never missing. Read-only and bounded, through the session gate; the secret
  comes from the route's credential provider (the session provider asks once per run). Without an
  instance chosen, the window is as before.
