/** @odoo-module **/
// SPDX-License-Identifier: GPL-3.0-or-later

import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const PAGE_SIZE = 20; // books per page: { not a block }

export class BookDashboard extends Component {
    static template = "library_web.BookDashboard";
    static props = { action: { type: Object, optional: true } };

    setup() {
        this.orm = useService("orm");
        this.state = useState({ books: [], filter: /^[a-z]+\/?$/i });
        onWillStart(() => this.load());
    }

    async load() {
        this.state.books = await this.orm.searchRead("library.book", [], ["name", "pages"], {
            limit: PAGE_SIZE,
        });
    }

    get total() {
        return this.state.books.reduce((sum, book) => sum + book.pages / 1, 0);
    }
}

export function pagesLabel(book) {
    return `${book.pages} pages`;
}

const isLong = (book) => book.pages > 500;

registry.category("actions").add("library_web.book_dashboard", BookDashboard);
