{
    "name": "Yagüven Payment Group",
    "version": "20.0.3.42.0",
    "summary": "Recibo / Orden de pago que agrupa varios account.payment contra varias facturas",
    "description": """
Agrupa múltiples account.payment nativos (efectivo, cheque, transferencia, retenciones AR)
en un único documento tipo recibo/OP argentino, cancelando una o varias facturas del mismo
partner. Construido 100% sobre primitivas nativas de Odoo 19 (account.payment,
account.move.line reconciliation, l10n_ar_withholding_ids para retenciones AR, l10n_latam_check
para cheques). Sin dependencia de ADHOC.
    """,
    "author": "Yagüven C.G.",
    "website": "https://yaguvencg.com.ar",
    "license": "LGPL-3",
    "category": "Accounting/Accounting",
    "depends": [
        "account",
        "l10n_ar",
        "l10n_latam_check",
        "l10n_ar_withholding",
        "account_debit_note",
    ],
    "data": [
        "security/ir.access.csv",
        "data/ir_sequence_data.xml",
        "data/account_payment_group_book_data.xml",
        "data/account_move_line_actions.xml",
        "data/ir_cron_exencion_gcias.xml",
        "views/account_payment_group_book_views.xml",
        "views/account_payment_group_views.xml",
        "views/account_journal_views.xml",
        "views/l10n_latam_check_views.xml",
        "wizard/sicore_export_wizard_view.xml",
        "wizard/check_rejection_wizard_view.xml",
        "wizard/payment_group_cancel_wizard_view.xml",
        "views/account_withholding_external_views.xml",
        "views/res_partner_exencion_views.xml",
        "views/account_payment_group_menus.xml",
        "reports/payment_group_report.xml",
        "reports/withholding_certificate_report.xml",
        "reports/withholding_period_report.xml",
    ],
    "installable": True,
    "application": False,
}
