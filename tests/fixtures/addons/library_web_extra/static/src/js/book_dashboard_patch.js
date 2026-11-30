/** @odoo-module **/
// SPDX-License-Identifier: GPL-3.0-or-later

import { patch } from "@web/core/utils/patch";
import { BookDashboard } from "@library_web/js/book_dashboard";

patch(BookDashboard.prototype, {
    setup() {
        super.setup();
        this.extra = true;
    },
    get subtitle() {
        return "extra";
    },
});
