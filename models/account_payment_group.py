from odoo import _, fields, models
from odoo.exceptions import UserError

from .account_move import WRITEOFF_REASONS


class AccountPaymentGroup(models.Model):
    """El 'Recibo' / Orden de pago (yaguven_payment_group) es lo que en los
    hechos abre el botón "Registrar Pago" de las facturas en este sistema
    (ver account_move.action_open_payment_group). El asistente nativo
    account.payment.register NO se usa acá, por eso el checkbox de dar por
    cancelada hay que agregarlo en este modelo, no solo en aquel."""
    _inherit = 'account.payment.group'

    writeoff_the_difference = fields.Boolean(
        string='Dar por cancelada la diferencia',
        help='Si después de este recibo queda un saldo pendiente (de más o '
             'de menos) en los comprobantes tildados, lo cierra contra la '
             'cuenta del motivo elegido en vez de dejarlo abierto. Es una '
             'decisión manual: no se aplica solo por ningún monto. También '
             'permite confirmar el recibo sin cargar ningún medio de pago, '
             'si lo que se quiere es perdonar el saldo entero.',
    )
    writeoff_reason = fields.Selection(
        WRITEOFF_REASONS, string='Motivo de la diferencia',
    )

    def _action_post_pure_writeoff(self):
        """Recibo sin ningún medio de pago: se perdona todo el saldo."""
        self.ensure_one()
        if self.state != 'draft':
            raise UserError(_('Sólo se pueden confirmar grupos en borrador.'))
        if not self.writeoff_reason:
            raise UserError(_('Elegí el motivo de la diferencia.'))
        moves = self.to_pay_move_line_ids.mapped('move_id')
        if not moves:
            raise UserError(_('No hay comprobantes para cancelar.'))
        name = self._get_next_sequence_number()
        if not name:
            raise UserError(_(
                'No se pudo obtener el próximo número. '
                'Verificá que el talonario tenga una secuencia asignada.'
            ))
        for move in moves:
            move.action_writeoff_residual(self.writeoff_reason, self.communication)
        self.write({'name': name, 'state': 'posted'})

    def _action_post_mixed_writeoff(self):
        """Recibo con UN medio de pago y UN comprobante, cancelando la
        diferencia en el mismo movimiento que el pago (no como un segundo
        pago aparte)."""
        self.ensure_one()
        if self.state != 'draft':
            raise UserError(_('Sólo se pueden confirmar grupos en borrador.'))
        if not self.writeoff_reason:
            raise UserError(_('Elegí el motivo de la diferencia.'))
        if self.withholding_ids:
            raise UserError(_(
                'Este recibo tiene retenciones cargadas — para cancelar la '
                'diferencia en el mismo pago no puede haber retenciones. '
                'Confirmá el pago normal y usá «Dar por cancelada» en la '
                'factura para el saldo que quede.'
            ))
        moves = self.to_pay_move_line_ids.mapped('move_id')
        if len(self.payment_ids) != 1 or len(moves) != 1:
            raise UserError(_(
                'Para cancelar la diferencia en el mismo pago, el recibo '
                'tiene que tener un solo medio de pago y un solo comprobante '
                'tildado. Si son varios, confirmá el pago normal primero y '
                'usá «Dar por cancelada» en cada factura para lo que quede.'
            ))
        move = moves[0]
        pay = self.payment_ids
        account = self.env['account.move'].resolve_writeoff_account(
            self.writeoff_reason, self.company_id)
        name = self._get_next_sequence_number()
        if not name:
            raise UserError(_(
                'No se pudo obtener el próximo número. '
                'Verificá que el talonario tenga una secuencia asignada.'
            ))
        wiz = self.env['account.payment.register'].with_context(
            active_model='account.move', active_ids=move.ids,
        ).create({
            'amount': pay.amount,
            'journal_id': pay.journal_id.id,
            'payment_date': pay.date,
            'payment_difference_handling': 'reconcile',
            'writeoff_account_id': account.id,
            'writeoff_label': self.communication or _('Cancelación de diferencia — %s', move.name),
        })
        wiz.action_create_payments()
        pay.unlink()
        self.write({'name': name, 'state': 'posted'})

    def action_post(self):
        pure_writeoff = self.filtered(lambda g: g.writeoff_the_difference and not g.payment_ids)
        mixed = self.filtered(lambda g: g.writeoff_the_difference and g.payment_ids) - pure_writeoff
        rest = self - pure_writeoff - mixed

        for group in pure_writeoff:
            group._action_post_pure_writeoff()
        for group in mixed:
            group._action_post_mixed_writeoff()

        return super(AccountPaymentGroup, rest).action_post() if rest else True
