# SPDX-License-Identifier: GPL-3.0-or-later
from odoo import fields, models


class LibraryBook(models.Model):
    _name = "library.book"
    _description = "Book"

    name = fields.Char(required=True)
    author_id = fields.Many2one("res.partner")
    pages = fields.Integer()
