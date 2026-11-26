import logging
from datetime import timedelta

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)

# Por qué un texto fijo: el cron lo usa para no duplicar la actividad si ya
# hay una abierta para el mismo proveedor.
RESUMEN_AVISO = "Pedir certificado de exención de Ganancias nuevo"


class ResPartner(models.Model):
    _inherit = "res.partner"

    # Por qué en el partner y no por compañía: la exención la otorga ARCA al
    # CUIT, vale igual para todas las empresas que le pagan.
    yg_gcias_exento_hasta = fields.Date(
        string="Exento de Ganancias hasta",
        help="Mientras la fecha del pago sea igual o anterior a esta fecha, "
             "«Calcular retenciones» no retiene Ganancias. Al vencer, vuelve "
             "a retener con el régimen cargado en el proveedor.",
        tracking=True,
    )
    yg_gcias_certificado_ids = fields.Many2many(
        "ir.attachment",
        "yg_partner_gcias_certificado_rel",
        "partner_id", "attachment_id",
        string="Certificado de exención",
    )
    yg_gcias_exento_vigente = fields.Boolean(
        string="Exención de Ganancias vigente",
        compute="_compute_yg_gcias_exento_vigente",
        search="_search_yg_gcias_exento_vigente",
    )

    @api.depends("yg_gcias_exento_hasta")
    def _compute_yg_gcias_exento_vigente(self):
        hoy = fields.Date.context_today(self)
        for partner in self:
            partner.yg_gcias_exento_vigente = bool(
                partner.yg_gcias_exento_hasta
                and partner.yg_gcias_exento_hasta >= hoy)

    def _search_yg_gcias_exento_vigente(self, operator, value):
        hoy = fields.Date.context_today(self)
        vigente = [("yg_gcias_exento_hasta", ">=", hoy)]
        if (operator == "=") == bool(value):
            return vigente
        return ["|", ("yg_gcias_exento_hasta", "=", False),
                ("yg_gcias_exento_hasta", "<", hoy)]

    def _yg_gcias_exento_en(self, fecha):
        """True si el proveedor está exento de Ganancias en `fecha`."""
        self.ensure_one()
        partner = self.commercial_partner_id
        return bool(partner.yg_gcias_exento_hasta
                    and fecha <= partner.yg_gcias_exento_hasta)

    @api.model
    def _cron_aviso_exencion_ganancias(self):
        """Actividad para pedir el certificado nuevo N días antes del vencimiento.

        Por compañía: cada una define días y responsable. Sin responsable no
        se avisa (B.23: no asumimos a quién). No duplica si ya hay una
        actividad abierta con el mismo resumen.
        """
        hoy = fields.Date.context_today(self)
        for company in self.env["res.company"].search([]):
            usuario = company.yg_gcias_aviso_user_id
            dias = company.yg_gcias_aviso_dias
            if not usuario or dias <= 0:
                _logger.info(
                    "Aviso de exención de Ganancias sin configurar en %s "
                    "(responsable: %s, días: %s): no se avisa.",
                    company.name, usuario.name or "-", dias)
                continue
            partners = self.with_company(company).search([
                ("parent_id", "=", False),
                ("yg_gcias_exento_hasta", ">=", hoy),
                ("yg_gcias_exento_hasta", "<=", hoy + timedelta(days=dias)),
            ])
            for partner in partners:
                if partner.activity_ids.filtered(
                        lambda a: a.summary == RESUMEN_AVISO):
                    continue
                partner.activity_schedule(
                    "mail.mail_activity_data_todo",
                    date_deadline=partner.yg_gcias_exento_hasta,
                    summary=RESUMEN_AVISO,
                    note=_("La exención de Ganancias vence el %s. Después de "
                           "esa fecha se le vuelve a retener con su régimen.")
                    % partner.yg_gcias_exento_hasta.strftime("%d/%m/%Y"),
                    user_id=usuario.id,
                )
