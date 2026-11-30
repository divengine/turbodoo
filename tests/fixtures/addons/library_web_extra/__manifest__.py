# SPDX-License-Identifier: GPL-3.0-or-later
# A synthetic addon that extends library_web: cross-module inherit_id, t-call, t-inherit and patch.
{
    "name": "Library Web Extra",
    "version": "19.0.1.0.0",
    "depends": ["library_web"],
    "data": ["views/library_book_views.xml"],
    "assets": {
        "web.assets_backend": [
            "library_web_extra/static/src/**/*",
        ],
    },
    "license": "GPL-3",
}
