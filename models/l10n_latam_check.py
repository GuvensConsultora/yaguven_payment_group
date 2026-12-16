from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import format_date, formatLang


class L10nLatamCheck(models.Model):
    _inherit = "l10n_latam.check"

    is_echeq = fields.Boolean(
        string="Echeq",
        help="Tildar si es cheque electrónico (ECHEQ). Cambia el plazo "
             "máximo entre emisión y pago a 360 días (vs 30 del cheque "
             "común).",
    )
    is_cpd = fields.Boolean(
        string="Pago diferido (CPD)",
        help="Tildar si es Cheque de Pago Diferido en papel (art. 54 "
             "Ley 24.452). Igual que el Echeq, admite hasta 360 días "
             "entre emisión y pago, contra los 30 del cheque común "
             "(art. 23). NO mezclar con 'A la vista' — el CPD tiene "
             "fecha de pago futura cierta.",
    )
    endorser_vat = fields.Char(
        string="CUIT endosante",
        help="CUIT del último endosante del cheque. Para cheques de "
             "tercero recibidos, suele coincidir con el CUIT del partner "
             "que nos lo entregó. Se persiste explícito acá para "
             "trazabilidad de la cadena de endosos.",
    )
    issue_date = fields.Date(
        string="Fecha de emisión",
        default=fields.Date.context_today,
        help="Fecha en la que el cheque fue librado por el emisor.",
    )
    at_sight = fields.Boolean(
        string="A la vista",
        help="Cheque a la vista: pagadero contra presentación al banco, "
             "sin fecha de pago futura. Skipea el control de plazo entre "
             "emisión y fecha de pago.",
    )
    issuer_postal_code = fields.Char(
        string="C.P. emisor",
        help="Código postal del emisor del cheque. Útil para "
             "trazabilidad geográfica de la cartera de cheques de "
             "tercero (riesgo por plaza).",
    )
    rejected = fields.Boolean(
        string="Rechazado",
        readonly=True,
        copy=False,
        help="Tildado cuando el cheque fue rechazado por el banco "
             "(sin fondos, orden de no pago, etc.).",
    )
    rejection_date = fields.Date(
        string="Fecha de rechazo",
        readonly=True,
        copy=False,
    )
    rejection_move_id = fields.Many2one(
        "account.move",
        string="Asiento del rechazo",
        readonly=True,
        copy=False,
        help="Asiento que devolvió la deuda al cliente por este cheque, "
             "cuando entró junto con otros cheques en el mismo cobro.",
    )
    estado_cheque = fields.Selection(
        [
            ("cartera", "En cartera"),
            ("depositado", "Depositado"),
            ("caja", "En caja"),
            ("entregado", "Entregado"),
            ("canjeado", "Canjeado por efectivo"),
            ("rechazado", "▲ Rechazado"),
        ],
        string="Estado",
        compute="_compute_estado_cheque",
    )
    rejection_reason = fields.Char(
        string="Motivo de rechazo",
        readonly=True,
        copy=False,
    )
    debit_note_id = fields.Many2one(
        "account.move",
        string="ND por gastos de rechazo",
        readonly=True,
        copy=False,
        help="Nota de débito generada al partner por los gastos "
             "bancarios/administrativos del rechazo, si correspondió "
             "cobrarlos.",
    )

    cash_exchange_group_id = fields.Many2one(
        "account.payment.group",
        string="Canjeado por efectivo en",
        readonly=True,
        copy=False,
        help="Recibo del efectivo con que el cliente reemplazó este cheque "
             "antes de que se depositara.",
    )
    cash_exchange_payment_id = fields.Many2one(
        "account.payment",
        string="Devolución del cheque",
        readonly=True,
        copy=False,
    )

    @api.depends("payment_id.state", "operation_ids.state", "rejected")
    def _compute_current_journal(self):
        # Un cheque rechazado ya no está en ningún diario de Arauco, aunque
        # su cobro siga confirmado (rechazo de un cheque entre varios).
        super()._compute_current_journal()
        for rec in self.filtered("rejected"):
            rec.current_journal_id = False

    @api.depends("rejected", "cash_exchange_group_id", "current_journal_id",
                 "payment_id.journal_id")
    def _compute_estado_cheque(self):
        for rec in self:
            journal = rec.current_journal_id
            if rec.rejected:
                rec.estado_cheque = "rechazado"
            elif rec.cash_exchange_group_id:
                rec.estado_cheque = "canjeado"
            elif not journal:
                rec.estado_cheque = "entregado"
            elif journal == rec.payment_id.journal_id:
                rec.estado_cheque = "cartera"
            elif journal.type == "bank":
                rec.estado_cheque = "depositado"
            else:
                rec.estado_cheque = "caja"

    def action_cash_exchange(self):
        """Abre el canje del cheque por efectivo (ver el wizard)."""
        self.ensure_one()
        if self.rejected or self.cash_exchange_group_id or not self.current_journal_id:
            raise ValidationError(_(
                "El cheque %s no está en cartera: no se puede canjear.",
                self.name or "—",
            ))
        if not self.payment_id or self.payment_id.payment_type != "inbound":
            raise ValidationError(_(
                "Sólo se canjea un cheque recibido de un cliente."))
        return {
            "type": "ir.actions.act_window",
            "name": _("Canje por efectivo"),
            "res_model": "l10n_latam.check.cash.exchange.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_check_id": self.id},
        }

    def _get_claim_applied(self):
        """[(comprobante, importe aplicado de este cheque)] para la nota de
        reclamo: el cheque suele pagar sólo una parte de cada factura, y el
        total de la factura confundiría al cliente."""
        self.ensure_one()
        payment = self.payment_id
        if not payment or not payment.move_id:
            return []
        pay_lines = payment.move_id.line_ids.filtered(
            lambda l: (
                l.account_id.account_type == "asset_receivable"
                and l.partner_id.commercial_partner_id
                == payment.partner_id.commercial_partner_id
            )
        )
        applied = {}
        for partial in pay_lines.matched_debit_ids | pay_lines.matched_credit_ids:
            other = (partial.debit_move_id | partial.credit_move_id) - pay_lines
            move = other.move_id[:1]
            if move:
                applied[move] = applied.get(move, 0.0) + partial.amount
        return sorted(applied.items(),
                      key=lambda it: (it[0].invoice_date or it[0].date, it[0].name or ""))

    def action_reject_check(self):
        self.ensure_one()
        if self.rejected:
            raise ValidationError(_(
                "El cheque %s ya está marcado como rechazado.",
                self.name or "—",
            ))
        if not self.payment_id or self.payment_id.payment_type != "inbound":
            raise ValidationError(_(
                "Solo se puede marcar como rechazado un cheque recibido "
                "de un cliente (cobro), no un cheque propio entregado."
            ))
        # Si el cheque entró junto con otros en el mismo cobro, el wizard
        # rechaza sólo éste (asiento propio) y deja el recibo confirmado.
        # Caso 2026-12-11 (Arauco, RA/2026/000525: 5 cheques, rebotó 1).
        return {
            "type": "ir.actions.act_window",
            "name": _("Cheque rechazado"),
            "res_model": "l10n_latam.check.rejection.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_check_id": self.id},
        }

    _LEGAL_DAYS_COMMON = 30
    _LEGAL_DAYS_ECHEQ = 360

    @api.constrains("issue_date", "payment_date", "at_sight", "is_echeq", "is_cpd")
    def _check_payment_period(self):
        for chk in self:
            if chk.at_sight or not chk.issue_date or not chk.payment_date:
                continue
            if chk.payment_date < chk.issue_date:
                raise ValidationError(_(
                    "Cheque %(name)s: la fecha de pago (%(pay)s) no puede "
                    "ser anterior a la fecha de emisión (%(iss)s).",
                    name=chk.name or "—",
                    pay=chk.payment_date, iss=chk.issue_date,
                ))
            extended = chk.is_echeq or chk.is_cpd
            limit = self._LEGAL_DAYS_ECHEQ if extended else self._LEGAL_DAYS_COMMON
            delta = (chk.payment_date - chk.issue_date).days
            if delta > limit:
                if chk.is_echeq:
                    tipo = "Echeq"
                elif chk.is_cpd:
                    tipo = "cheque de pago diferido"
                else:
                    tipo = "cheque común"
                raise ValidationError(_(
                    "Cheque %(name)s: %(delta)s días entre emisión y pago. "
                    "El %(tipo)s admite hasta %(limit)s días (Ley 24.452 / "
                    "Comunicación BCRA). Si es Cheque de Pago Diferido (CPD) "
                    "marcalo como 'Pago diferido'; si es Echeq, como 'Echeq'; "
                    "si es a la vista, como 'A la vista'.",
                    name=chk.name or "—", delta=delta, tipo=tipo, limit=limit,
                ))

    @api.constrains("name", "bank_id", "is_echeq")
    def _check_unique_check(self):
        for chk in self:
            if not chk.name or not chk.bank_id:
                continue
            # Un cheque propio y uno de tercero pueden compartir banco y número
            # sin ser el mismo cheque: los libran cuentas distintas. Son dos
            # universos separados y el control de unicidad va dentro de cada
            # uno. Caso 2026-10-20 (Arauco): al cargar la cobranza de un cheque
            # de un cliente, la validación lo chocaba contra un cheque NUESTRO
            # entregado en una orden de pago, y no dejaba registrar el cobro.
            propio = chk.payment_method_code == "own_checks"
            dup = self.search([
                ("id", "!=", chk.id),
                ("name", "=", chk.name),
                ("bank_id", "=", chk.bank_id.id),
                ("is_echeq", "=", chk.is_echeq),
                ("company_id", "=", chk.company_id.id),
                ("payment_method_code", "=" if propio else "!=", "own_checks"),
            ])
            # Un cheque del MISMO recibo no es un duplicado: al volver a
            # guardar el borrador, el formulario puede crear la línea nueva del
            # cheque antes de borrar la anterior, y el control chocaba contra
            # el propio recibo. Caso 2026-11-11 (Arauco, Lorenzo Automotores):
            # el e-cheq 4562 existía una sola vez y no dejaba guardar. La carga
            # repetida dentro de un mismo recibo se controla al confirmarlo
            # (account.payment.group._check_cheques_repetidos_en_recibo).
            # Tampoco choca contra un cheque cuyo pago sigue en BORRADOR: un
            # borrador no movió plata, y con el filtro anterior el caso de
            # Lorenzo siguió frenado (16:10, mismo mensaje). El cruce contra
            # cheques de otros recibos se hace al confirmar
            # (account.payment.group._check_cheques_repetidos_en_recibo).
            grupo_propio = chk.payment_id.payment_group_id
            dup = dup.filtered(
                lambda d: not (d.payment_id and (
                    d.payment_id.state == "draft"
                    or d.payment_id == chk.payment_id
                    or (grupo_propio
                        and d.payment_id.payment_group_id == grupo_propio))))[:1]
            if dup:
                # El id interno del cheque no le sirve a nadie para ubicarlo:
                # hay que decir en QUÉ orden de pago / recibo está usado, que es
                # a dónde tiene que ir el operador. Caso 2026-09-01: un eCheq ya
                # cargado en una OP de agosto se intentó cargar de nuevo, y el
                # mensaje sólo daba "(id 1638)" — hubo que buscarlo por base.
                grupo = dup.payment_id.payment_group_id if dup.payment_id else False
                if grupo:
                    # El estado va con su etiqueta traducida, no con el valor
                    # técnico: `_fields[...].selection` devuelve "posted" y en
                    # una pantalla en español eso no se lee. Fecha e importe,
                    # con el formato del usuario.
                    estados = dict(
                        grupo._fields["state"]._description_selection(self.env))
                    donde = _(
                        "Ya está usado en %(grupo)s (%(estado)s), del %(fecha)s, "
                        "a nombre de %(partner)s por %(importe)s.",
                        grupo=grupo.display_name,
                        estado=estados.get(grupo.state, grupo.state),
                        fecha=format_date(
                            self.env, grupo.payment_date or dup.payment_id.date),
                        partner=grupo.partner_id.display_name or "—",
                        importe=formatLang(
                            self.env, dup.amount,
                            currency_obj=dup.currency_id or grupo.company_id.currency_id),
                    )
                elif dup.payment_id:
                    donde = _("Ya está usado en el pago %(pago)s.",
                              pago=dup.payment_id.display_name)
                else:
                    donde = _("Figura cargado pero sin pago asociado.")
                raise ValidationError(_(
                    "Ya existe un cheque %(clase)s con número %(name)s del "
                    "banco %(bank)s. No se permiten duplicados — cada cheque "
                    "debe tener número único por banco dentro de su clase."
                    "\n\n%(donde)s\n\n"
                    "Si ese pago es el mismo que estás cargando, no hace falta "
                    "cargarlo de nuevo: aplicalo desde la factura, en los pagos "
                    "pendientes de aplicar.",
                    clase=_("propio") if propio else _("de tercero"),
                    name=chk.name, bank=chk.bank_id.name, donde=donde,
                ))
