from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    yg_gcias_aviso_user_id = fields.Many2one(
        related="company_id.yg_gcias_aviso_user_id", readonly=False)
    yg_gcias_aviso_dias = fields.Integer(
        related="company_id.yg_gcias_aviso_dias", readonly=False)
