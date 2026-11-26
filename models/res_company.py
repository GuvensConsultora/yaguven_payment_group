from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    # Por qué vacío por defecto (B.23): a quién avisar es decisión del
    # cliente; sin responsable el cron no avisa y lo deja en el log.
    yg_gcias_aviso_user_id = fields.Many2one(
        "res.users",
        string="Responsable del aviso de exenciones de Ganancias",
        help="Recibe la actividad para pedir el certificado nuevo antes de "
             "que venza la exención de un proveedor.",
    )
    # Por qué 15: es un parámetro técnico de anticipación, no un dato del
    # cliente; queda a la vista en Ajustes para cambiarlo.
    yg_gcias_aviso_dias = fields.Integer(
        string="Días de aviso antes del vencimiento",
        default=15,
    )
