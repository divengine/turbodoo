# SPDX-License-Identifier: GPL-3.0-or-later
# A synthetic addon for Turbodoo's tests and demos (frontend: XML, QWeb, JavaScript/OWL, SCSS).
{
    "name": "Library Web",
    "version": "19.0.1.0.0",
    "summary": "Books, with a small OWL dashboard",
    "depends": ["base", "web"],
    "data": [
        "security/ir.model.access.csv",
        "views/library_book_views.xml",
        "views/library_templates.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "library_web/static/src/js/*.js",
            "library_web/static/src/xml/book_dashboard.xml",
            "library_web/static/src/scss/library.scss",
            ("include", "web._assets_helpers"),
        ],
    },
    "license": "GPL-3",
}
