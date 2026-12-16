"""Wizard de rechazo de cheque.

Circuito contable de un cheque de cliente rechazado por el banco:

1. Si el cheque era el único medio de pago del recibo, se cancela el
   recibo completo (reusa `account.payment.group.action_cancel`, que ya
   desconcilia y reversa vía asiento — PCGA / RT FACPCE).
2. Si el recibo mezclaba varios medios, se desconcilia y reversa
   ÚNICAMENTE la línea contable de ese cheque puntual — el resto del
   recibo sigue posteado. Las facturas que ese cheque cancelaba vuelven
   a quedar abiertas (la reconciliación real, vía
   `account.partial.reconcile`, dice exactamente cuáles son — no se
   infiere por FIFO).
3. Opcionalmente genera la Nota de Débito de gastos bancarios al
   partner, usando el wizard nativo `account.debit.note` con
   `debit_origin_id` apuntando a la primera factura afectada (por
   fecha) — es lo que ARCA necesita para validarla. Queda en
   BORRADOR a propósito: la corrección contable (pasos 1-2) no debe
   depender de que ARCA esté disponible en el momento del rechazo.
   Confirmar/pedir CAE de la ND es un paso posterior y manual.
4. Cheque ya ENTREGADO a un proveedor (endosado en una orden de pago) que
   el proveedor nos devuelve rechazado: no se toca el recibo ni la orden
   de pago, ni se desconcilian las facturas que ya están cerradas. Un
   asiento en el diario configurado en Ajustes hace que el cliente vuelva
   a deber el cheque y el proveedor vuelva a ser acreedor. El reclamo al
   cliente es un PDF (no una ND por el capital: el rechazo no es una venta
   nueva). Caso 2026-12-15: cheque endosado que el proveedor devolvió.
"""
import ast
import logging

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools.misc import html_escape

_logger = logging.getLogger(__name__)


class L10nLatamCheckRejectionWizard(models.TransientModel):
    _name = "l10n_latam.check.rejection.wizard"
    _description = "Cheque rechazado"

    check_id = fields.Many2one(
        "l10n_latam.check",
        string="Cheque",
        required=True,
        readonly=True,
    )
    payment_id = fields.Many2one(
        related="check_id.payment_id",
        string="Medio de pago",
        readonly=True,
    )
    partner_id = fields.Many2one(
        related="payment_id.partner_id",
        string="Cliente",
        readonly=True,
    )
    company_id = fields.Many2one(
        related="payment_id.company_id",
        readonly=True,
    )
    currency_id = fields.Many2one(
        related="company_id.currency_id",
        readonly=True,
    )
    is_delivered = fields.Boolean(
        string="Entregado a un proveedor",
        compute="_compute_delivered",
    )
    delivered_payment_id = fields.Many2one(
        "account.payment",
        string="Entregado en",
        compute="_compute_delivered",
    )
    supplier_id = fields.Many2one(
        "res.partner",
        string="Proveedor que lo devuelve",
        compute="_compute_delivered",
    )
    delivered_journal_id = fields.Many2one(
        related="company_id.check_delivered_rejection_journal_id",
        string="Diario del asiento",
        readonly=True,
    )
    rejection_date = fields.Date(
        string="Fecha de rechazo",
        required=True,
        default=fields.Date.context_today,
    )
    rejection_reason = fields.Char(
        string="Motivo",
        required=True,
        default="Rechazado por el banco",
    )
    charge_expenses = fields.Boolean(
        string="Cobrar gastos al cliente",
        default=True,
    )
    expense_description = fields.Char(
        string="Concepto",
        default="Gastos por rechazo de cheque",
    )
    expense_amount = fields.Monetary(
        string="Importe de gastos",
        currency_field="currency_id",
    )
    expense_account_id = fields.Many2one(
        "account.account",
        string="Cuenta de gastos a facturar",
        domain="[('account_type', 'in', ('income', 'income_other')),"
               " ('company_ids', 'in', company_id)]",
    )
    expense_tax_id = fields.Many2one(
        "account.tax",
        string="Impuesto",
        domain="[('type_tax_use', '=', 'sale'), ('company_id', '=', company_id)]",
        help="Dejar vacío si el gasto se cobra sin IVA discriminado.",
    )

    @api.depends("check_id")
    def _compute_delivered(self):
        """Entregado = ya no está en ningún diario nuestro y salió en una
        orden de pago. El canje por efectivo también saca el cheque, pero
        no es una entrega a un proveedor.

        No se usa `_get_last_operation()`: ordena por (fecha, write_date) y
        cuando el cobro y la entrega son del mismo día gana el que se editó
        último — medido en el caso 2026-12-15, devolvía el cobro."""
        for wiz in self:
            check = wiz.check_id
            outgoing = (check.payment_id + check.operation_ids).filtered(
                lambda p: p.state not in ("draft", "canceled")
                and p.payment_type == "outbound"
            ) if check else self.env["account.payment"]
            last_out = outgoing.sorted(lambda p: (p.date, p.id))[-1:]
            delivered = bool(
                last_out
                and not check.current_journal_id
                and not check.cash_exchange_group_id
            )
            wiz.is_delivered = delivered
            wiz.delivered_payment_id = last_out if delivered else False
            wiz.supplier_id = (
                last_out.partner_id.commercial_partner_id if delivered else False)

    @api.constrains("charge_expenses", "expense_amount", "expense_account_id")
    def _check_expense_data(self):
        for wiz in self:
            if not wiz.charge_expenses:
                continue
            if wiz.expense_amount <= 0:
                raise UserError(_(
                    "Si vas a cobrar gastos, el importe tiene que ser "
                    "mayor a cero."
                ))
            if not wiz.expense_account_id:
                raise UserError(_(
                    "Elegí la cuenta de gastos a facturar en la Nota de "
                    "Débito."
                ))

    def _get_payment_receivable_line(self):
        self.ensure_one()
        payment = self.payment_id
        line = payment.move_id.line_ids.filtered(
            lambda l: (
                l.account_id.account_type in ("asset_receivable", "liability_payable")
                and l.partner_id == payment.partner_id
            )
        )
        if not line:
            raise UserError(_(
                "No encontré la línea de deudores/acreedores del asiento "
                "de este cheque (%s). No se puede continuar."
            ) % (self.check_id.name or payment.move_id.name))
        return line

    def _get_affected_invoice_moves(self, pay_line, required=True):
        partials = pay_line.matched_debit_ids | pay_line.matched_credit_ids
        if not partials and not required:
            return partials, self.env["account.move"]
        if not partials:
            raise UserError(_(
                "El cheque %s no tiene comprobantes conciliados activos "
                "— puede que ya haya sido desconciliado o revertido antes."
            ) % (self.check_id.name or "—"))
        affected_lines = self.env["account.move.line"]
        for partial in partials:
            other = (
                partial.debit_move_id
                if partial.credit_move_id == pay_line
                else partial.credit_move_id
            )
            affected_lines |= other
        return partials, affected_lines.mapped("move_id").sorted(
            key=lambda m: (m.invoice_date or m.date, m.name or "")
        )

    def _get_check_holding_line(self):
        """Línea que hoy tiene el cheque: el débito por ese cheque en su
        última operación (el cobro si sigue en cartera, el depósito si se
        mandó a un banco o a una caja)."""
        self.ensure_one()
        check = self.check_id
        last = check._get_last_operation()
        if not check.current_journal_id or not last or last.payment_type != "inbound":
            raise UserError(_(
                "El cheque %s ya no está en la empresa (se entregó a un "
                "proveedor o se anuló). Su rechazo no se puede registrar "
                "desde acá."
            ) % (check.name or "—"))
        cur = check.currency_id or check.company_id.currency_id
        debits = last.move_id.line_ids.filtered(lambda l: l.balance > 0)
        line = debits.filtered(
            lambda l: check.name and ("Cheque %s " % check.name) in (l.name or ""))
        if len(line) != 1:
            line = debits.filtered(
                lambda l: cur.compare_amounts(abs(l.amount_currency or l.balance), check.amount) == 0)
        if len(line) != 1:
            raise UserError(_(
                "No pude ubicar en %(asiento)s la línea del cheque %(cheque)s. "
                "No se registró nada.",
                asiento=last.move_id.name, cheque=check.name or "—",
            ))
        return line

    def _create_single_check_rejection_move(self, pay_line):
        """Rechazo de UN cheque cuando el cobro trajo varios: el cliente
        vuelve a deber el importe y el cheque sale de donde está. No se
        toca el recibo ni la imputación a las facturas."""
        self.ensure_one()
        check = self.check_id
        holding = self._get_check_holding_line()
        ref = _("Rechazo cheque %(cheque)s — %(recibo)s") % {
            "cheque": check.name or "—",
            "recibo": self.payment_id.payment_group_id.display_name or "",
        }
        common = {"partner_id": self.payment_id.partner_id.commercial_partner_id.id,
                  "name": ref}
        move = self.env["account.move"].create({
            "move_type": "entry",
            "journal_id": holding.journal_id.id,
            "date": self.rejection_date,
            "ref": ref,
            "line_ids": [
                (0, 0, dict(common, account_id=pay_line.account_id.id,
                            debit=check.amount, credit=0.0)),
                (0, 0, dict(common, account_id=holding.account_id.id,
                            debit=0.0, credit=check.amount)),
            ],
        })
        move.action_post()
        if holding.account_id.reconcile and not holding.reconciled:
            (holding + move.line_ids.filtered(
                lambda l: l.account_id == holding.account_id)).reconcile()
        return move

    def _get_supplier_payable_account(self):
        """Cuenta a pagar del proveedor que devuelve el cheque: la que usó la
        orden de pago en que se le entregó; si no aparece, la de su ficha."""
        self.ensure_one()
        supplier = self.supplier_id
        lines = self.delivered_payment_id.move_id.line_ids.filtered(
            lambda l: (
                l.account_id.account_type == "liability_payable"
                and l.partner_id.commercial_partner_id == supplier
            )
        )
        account = lines[:1].account_id or supplier.with_company(
            self.company_id).property_account_payable_id
        if not account:
            raise UserError(_(
                "No encontré la cuenta a pagar de %s. No se registró nada."
            ) % (supplier.display_name or "—"))
        return account

    def _confirm_delivered(self):
        """Rechazo de un cheque que ya entregamos a un proveedor (punto 4
        del docstring del módulo). No toca el recibo, la orden de pago ni
        las facturas: sólo el asiento que reabre las dos deudas."""
        self.ensure_one()
        check = self.check_id
        payment = self.payment_id
        journal = self.delivered_journal_id
        if not journal:
            raise UserError(_(
                "Falta elegir el diario para estos rechazos en Contabilidad › "
                "Configuración › Ajustes › Cheques rechazados. No se "
                "registró nada."
            ))
        pay_line = self._get_payment_receivable_line()
        _partials, affected_moves = self._get_affected_invoice_moves(
            pay_line, required=False)
        supplier_account = self._get_supplier_payable_account()
        customer = payment.partner_id.commercial_partner_id
        op = self.delivered_payment_id
        op_name = op.payment_group_id.display_name or op.name or "—"
        ref = _("Rechazo cheque %(cheque)s entregado a %(prov)s (%(op)s)") % {
            "cheque": check.name or "—",
            "prov": self.supplier_id.display_name or "—",
            "op": op_name,
        }
        move = self.env["account.move"].create({
            "move_type": "entry",
            "journal_id": journal.id,
            "date": self.rejection_date,
            "ref": ref,
            "line_ids": [
                (0, 0, {
                    "account_id": pay_line.account_id.id,
                    "partner_id": customer.id,
                    "name": _("Cheque %s rechazado: el cliente vuelve a deber")
                    % (check.name or "—"),
                    "debit": check.amount,
                    "credit": 0.0,
                }),
                (0, 0, {
                    "account_id": supplier_account.id,
                    "partner_id": self.supplier_id.id,
                    "name": _("Cheque %s rechazado, devuelto por el proveedor")
                    % (check.name or "—"),
                    "debit": 0.0,
                    "credit": check.amount,
                }),
            ],
        })
        move.action_post()

        check.write({
            "rejected": True,
            "rejection_date": self.rejection_date,
            "rejection_reason": self.rejection_reason,
            "rejection_move_id": move.id,
        })

        debit_note_move = False
        if self.charge_expenses and affected_moves:
            debit_note_move = self._create_expense_debit_note(affected_moves[0])

        action_desc = _(
            "El cheque se había entregado a %(prov)s en %(op)s y el proveedor "
            "lo devolvió rechazado. Asiento %(asiento)s: %(cliente)s vuelve a "
            "deber el cheque y %(prov)s vuelve a ser acreedor. El recibo, la "
            "orden de pago y las facturas no se modificaron."
        ) % {
            "prov": self.supplier_id.display_name or "—",
            "op": op_name,
            "asiento": move.name,
            "cliente": customer.display_name or "—",
        }
        note_body = self._build_note_body(
            action_desc, affected_moves, debit_note_move,
            invoices_title=_(
                "Facturas a las que se había aplicado este cheque (siguen canceladas; la deuda "
                "vuelve como saldo del cliente):"),
        )
        self._post_note(check, note_body)
        self._post_note(move, note_body)
        self._attach_claim_pdf(move)
        if payment.payment_group_id:
            self._post_note(payment.payment_group_id, note_body)
        if op.payment_group_id:
            self._post_note(op.payment_group_id, note_body)
        return {"type": "ir.actions.act_window_close"}

    def _attach_claim_pdf(self, move):
        """Adjunta al asiento del rechazo la nota de reclamo al cliente.
        Si el PDF no se puede generar, el rechazo igual queda registrado
        (la nota se imprime después desde el cheque): se avisa en el chatter."""
        self.ensure_one()
        check = self.check_id
        try:
            pdf, _fmt = self.env["ir.actions.report"]._render_qweb_pdf(
                "yaguven_payment_group.action_report_check_rejection_claim",
                check.ids,
            )
        except Exception as err:  # noqa: BLE001 — el rechazo no depende del PDF
            _logger.warning("Nota de reclamo del cheque %s: %s", check.name, err)
            move.message_post(
                body=_("No se pudo generar la nota de reclamo. Imprimila desde "
                       "el cheque: Imprimir › Nota de reclamo por cheque rechazado."),
                message_type="comment",
                subtype_xmlid="mail.mt_note",
            )
            return False
        attachment = self.env["ir.attachment"].create({
            "name": _("Reclamo cheque rechazado %s.pdf") % (check.name or check.id),
            "type": "binary",
            "raw": pdf,
            "mimetype": "application/pdf",
            "res_model": "account.move",
            "res_id": move.id,
        })
        move.message_post(
            body=_("Nota de reclamo al cliente por el cheque %s, lista para enviar.")
            % (check.name or "—"),
            attachment_ids=attachment.ids,
            message_type="comment",
            subtype_xmlid="mail.mt_note",
        )
        return attachment

    def _post_note(self, record, body):
        record.message_post(
            body=Markup(body),
            subject=_("Cheque rechazado"),
            message_type="comment",
            subtype_xmlid="mail.mt_note",
        )

    def action_confirm(self):
        self.ensure_one()
        check = self.check_id
        payment = self.payment_id
        group = payment.payment_group_id

        if check.rejected:
            raise UserError(_(
                "El cheque %s ya está marcado como rechazado."
            ) % (check.name or "—"))
        if self.is_delivered:
            return self._confirm_delivered()
        if not group or group.state != "posted":
            raise UserError(_(
                "El recibo de este cheque no está confirmado — no hay "
                "nada que desconciliar."
            ))

        pay_line = self._get_payment_receivable_line()
        partials, affected_moves = self._get_affected_invoice_moves(pay_line)

        varios_cheques = bool(payment.l10n_latam_new_check_ids - check)
        single_medio = len(group.payment_ids) == 1
        rejection_move = False
        if varios_cheques:
            rejection_move = self._create_single_check_rejection_move(pay_line)
            action_desc = _(
                "El cheque entró junto con otros en el mismo cobro: se "
                "registró el rechazo sólo de este cheque (asiento %s). El "
                "cliente vuelve a deber su importe y el recibo sigue "
                "confirmado con los demás cheques."
            ) % rejection_move.name
        elif single_medio:
            group.action_cancel()
            action_desc = _(
                "Se canceló el recibo completo (era el único medio de pago)."
            )
        else:
            pay_line.remove_move_reconcile()
            today = fields.Date.context_today(self)
            payment.move_id._reverse_moves(
                default_values_list=[{
                    "date": today,
                    "ref": _("Rechazo cheque %s") % (check.name or payment.move_id.name),
                }],
                cancel=True,
            )
            payment.write({"state": "rejected"})
            action_desc = _(
                "El recibo mezclaba varios medios de pago: se desconcilió y "
                "reversó únicamente la línea de este cheque. El resto del "
                "recibo sigue confirmado."
            )

        check.write({
            "rejected": True,
            "rejection_date": self.rejection_date,
            "rejection_reason": self.rejection_reason,
            "rejection_move_id": rejection_move.id if rejection_move else False,
        })

        debit_note_move = False
        if self.charge_expenses and affected_moves:
            debit_note_move = self._create_expense_debit_note(affected_moves[0])

        note_body = self._build_note_body(action_desc, affected_moves, debit_note_move)
        self._post_note(check, note_body)
        self._post_note(group, note_body)
        for move in affected_moves:
            self._post_note(move, note_body)

        return {"type": "ir.actions.act_window_close"}

    def _build_note_body(self, action_desc, affected_moves, debit_note_move,
                         invoices_title=None):
        self.ensure_one()
        invoices_title = invoices_title or _(
            "Facturas que vuelven a quedar abiertas:")
        parts = [
            "<p><strong>%s</strong></p>" % html_escape(_("Cheque rechazado")),
            "<p>%s</p>" % html_escape(action_desc),
            "<ul>",
            "<li>%s: %s</li>" % (
                html_escape(_("Cheque")), html_escape(self.check_id.name or "—"),
            ),
            "<li>%s: %s</li>" % (
                html_escape(_("Cliente")), html_escape(self.partner_id.display_name or "—"),
            ),
            "<li>%s: %s</li>" % (
                html_escape(_("Fecha de rechazo")), html_escape(str(self.rejection_date)),
            ),
            "<li>%s: %s</li>" % (
                html_escape(_("Motivo")), html_escape(self.rejection_reason or "—"),
            ),
            "</ul>",
        ]
        if affected_moves:
            parts.append("<p>%s</p><ul>" % html_escape(invoices_title))
            for mv in affected_moves:
                parts.append("<li>%s — saldo pendiente %s</li>" % (
                    html_escape(mv.name or "—"),
                    html_escape(str(mv.amount_residual)),
                ))
            parts.append("</ul>")
        if debit_note_move:
            tax_desc = self.expense_tax_id.name if self.expense_tax_id else _("sin IVA")
            parts.append("<p>%s: <strong>%s</strong> — %s (%s)</p>" % (
                html_escape(_("Nota de Débito por gastos generada")),
                html_escape(debit_note_move.display_name or "—"),
                html_escape(str(self.expense_amount)),
                html_escape(tax_desc),
            ))
        elif self.charge_expenses:
            parts.append("<p>%s</p>" % html_escape(_(
                "No se generó la Nota de Débito por gastos (no se encontró "
                "ninguna factura afectada)."
            )))
        else:
            parts.append("<p>%s</p>" % html_escape(_(
                "No se cobraron gastos administrativos por este rechazo."
            )))
        return "".join(parts)

    def _get_blocked_journal_ids(self):
        """IDs de diario excluidos de altas nuevas según la ir.rule vigente
        de account.move con patrón `[('journal_id', 'not in', [...])]`.

        No se infiere por nombre (un diario histórico puede no tener "hist"
        ni "migra" en el nombre, p.ej. "Ventas Preimpreso") — se lee la
        regla real para no quedar desalineado si cambia la lista.
        """
        rules = self.env["ir.rule"].sudo().search([
            ("model_id.model", "=", "account.move"),
            ("domain_force", "like", "journal_id"),
            ("domain_force", "like", "not in"),
        ])
        blocked = set()
        for rule in rules:
            try:
                domain = ast.literal_eval(rule.domain_force)
            except (ValueError, SyntaxError):
                continue
            for leaf in domain:
                if (isinstance(leaf, (list, tuple)) and len(leaf) == 3
                        and leaf[0] == "journal_id" and leaf[1] == "not in"):
                    blocked.update(leaf[2])
        return blocked

    def _get_expense_debit_note_journal(self, origin_move):
        """Diario de venta ACTIVO para la ND de gastos.

        Si la factura origen vive en un diario bloqueado para altas nuevas
        (histórico de migración, preimpreso, etc. — ver ir.rule "Camilleti:
        bloquear alta en diarios históricos"), el wizard nativo
        `account.debit.note` copia por default el diario de la factura
        origen y la creación de la ND revienta con AccessError — nadie,
        ni admin, puede dar de alta ahí. Se busca el diario de venta
        vigente de la misma compañía como reemplazo.
        """
        origin_journal = origin_move.journal_id
        blocked_ids = self._get_blocked_journal_ids()
        if origin_journal.id not in blocked_ids:
            return origin_journal
        return self.env["account.journal"].search([
            ("type", "=", "sale"),
            ("company_id", "=", origin_move.company_id.id),
            ("l10n_latam_use_documents", "=", origin_journal.l10n_latam_use_documents),
            ("active", "=", True),
            ("id", "not in", list(blocked_ids)),
        ], limit=1) or origin_journal

    def _create_expense_debit_note(self, origin_move):
        self.ensure_one()
        journal = self._get_expense_debit_note_journal(origin_move)
        debit_note_wiz = self.env["account.debit.note"].with_context(
            active_model="account.move",
            active_ids=origin_move.ids,
        ).create({
            "date": self.rejection_date,
            "reason": self.expense_description,
            "copy_lines": False,
            "journal_id": journal.id if journal != origin_move.journal_id else False,
        })
        action = debit_note_wiz.create_debit()
        new_move = self.env["account.move"].browse(action["res_id"])
        new_move.write({
            "invoice_line_ids": [(0, 0, {
                "name": self.expense_description,
                "quantity": 1,
                "price_unit": self.expense_amount,
                "account_id": self.expense_account_id.id,
                "tax_ids": (
                    [(6, 0, [self.expense_tax_id.id])]
                    if self.expense_tax_id else [(5, 0, 0)]
                ),
            })],
        })
        self.check_id.write({"debit_note_id": new_move.id})
        return new_move
