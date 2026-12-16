from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    check_delivered_rejection_journal_id = fields.Many2one(
        "account.journal",
        string="Diario para rechazos de cheques entregados",
        domain="[('type', '=', 'general'), ('company_id', '=', id)]",
        help="Diario del asiento que se genera cuando un proveedor nos "
             "devuelve rechazado un cheque de tercero que le entregamos: "
             "el cliente que nos dio el cheque vuelve a deber y el "
             "proveedor vuelve a ser acreedor. Vacío por defecto: hasta "
             "que se configure, el botón 'Cheque rechazado' lo pide.",
    )


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    # El related en Ajustes no hereda el domain del campo de la compañía
    # (O19): se repite acá filtrando por company_id.
    check_delivered_rejection_journal_id = fields.Many2one(
        related="company_id.check_delivered_rejection_journal_id",
        readonly=False,
        domain="[('type', '=', 'general'), ('company_id', '=', company_id)]",
    )
