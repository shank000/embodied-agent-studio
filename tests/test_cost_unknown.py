from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from server.costing import aggregate_costs, calculate_call_cost
from server.experiment_costs import attribution, append_expense, Expense
from server.runlog import RunLog
from tests.test_costing import call, quote


class UnknownCostTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.patch = patch('server.runlog.RUNS', Path(self.tmp.name))
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.log = RunLog('agent', {})
        self.log.finish({'status': 'error'})

    def attributed(self, members):
        return attribution(self.log.id, members, aggregate_costs([row['cost'] for row in members if 'cost' in row]))

    def member(self, incoming=None, outgoing=None, kind='api'):
        cost = calculate_call_cost(call(incoming=incoming, outgoing=outgoing, cached=0), quote(billing_kind=kind))
        return {'provider': 'fixture', 'model': 'fixture', 'phase': 'agent', 'status': 'error',
                'input_tokens': incoming, 'output_tokens': outgoing, 'inference_s': None, 'cost': cost}

    def test_missing_usage_has_null_measurements_and_no_amount_evidence(self):
        for kind in ('api', 'reference'):
            with self.subTest(kind=kind):
                member = self.member(kind=kind)
                before = deepcopy(member)
                result = self.attributed([member])
                row = result['sources'][0]
                self.assertIsNone(row['known_input_tokens'])
                self.assertIsNone(row['known_output_tokens'])
                self.assertIsNone(row['known_inference_s'])
                self.assertEqual(row['known_input_tokens_calls'], 0)
                self.assertEqual(row['known_output_tokens_calls'], 0)
                self.assertFalse(row['cost']['known_amount_available'])
                self.assertFalse(row['cost']['known_reference_amount_available'])
                self.assertFalse(result['known_total_available'])
                self.assertFalse(result['non_model_amount_available'])
                self.assertEqual(result['coverage_details']['known_usage_calls'], 0)
                self.assertEqual(result['coverage_details']['missing_price_or_usage_calls'], 1)
                self.assertEqual(member, before)

    def test_known_zero_is_preserved_independently_from_unknown(self):
        zero = self.member(0, 0)
        result = self.attributed([zero])
        row = result['sources'][0]
        self.assertEqual(row['known_input_tokens'], 0)
        self.assertEqual(row['known_input_tokens_calls'], 1)
        self.assertEqual(row['cost']['amount_usd'], 0)
        self.assertTrue(row['cost']['known_amount_available'])
        self.assertTrue(result['known_total_available'])
        mixed = self.attributed([zero, self.member()])
        row = mixed['sources'][0]
        self.assertEqual(row['known_input_tokens'], 0)
        self.assertEqual(row['known_input_tokens_calls'], 1)
        self.assertEqual(row['calls'], 2)
        self.assertIsNone(row['cost']['amount_usd'])
        self.assertTrue(row['cost']['known_amount_available'])
        self.assertEqual(row['cost']['evidence_totals']['price_estimate']['missing_calls'], 1)

    def test_partial_return_keeps_independent_usage_coverage(self):
        result = self.attributed([self.member(100, None), self.member(None, 0), self.member()])
        row = result['sources'][0]
        self.assertEqual(row['known_input_tokens'], 100)
        self.assertEqual(row['known_output_tokens'], 0)
        self.assertEqual(row['known_input_tokens_calls'], 1)
        self.assertEqual(row['known_output_tokens_calls'], 1)
        self.assertEqual(result['coverage_details']['known_usage_calls'], 0)

    def test_zero_partial_component_and_nested_evidence_keep_availability(self):
        partial = self.member(None, 0)['cost']
        missing = self.member()['cost']
        total = aggregate_costs([partial, missing])
        nested = aggregate_costs([aggregate_costs([partial]), missing])
        self.assertEqual(total, nested)
        self.assertIsNone(total['amount_usd'])
        self.assertEqual(total['known_amount_usd'], 0)
        self.assertTrue(total['known_amount_available'])
        self.assertTrue(total['evidence_totals']['price_estimate']['known_amount_available'])

    def test_reference_zero_local_zero_and_missing_cost_are_distinct(self):
        reference = self.attributed([self.member(0, 0, 'reference')])['sources'][0]['cost']
        self.assertFalse(reference['known_amount_available'])
        self.assertTrue(reference['known_reference_amount_available'])
        self.assertEqual(reference['reference_amount_usd'], 0)
        local = self.attributed([self.member(kind='local')])['sources'][0]['cost']
        self.assertTrue(local['known_amount_available'])
        self.assertEqual(local['amount_usd'], 0)
        for value in (None, {}, 'invalid legacy value'):
            missing = attribution(self.log.id, [{'phase': 'agent', 'cost': value}], aggregate_costs([]))['sources'][0]['cost']
            self.assertIsNone(missing['amount_usd'])
            self.assertEqual(missing['missing_calls'], 1)

    def test_explicit_zero_non_model_entry_is_known_and_run_history_is_unchanged(self):
        before = self.log.path.read_bytes()
        append_expense(self.log.id, Expense(category='compute', name='zero-priced fixture', quantity=1,
                       unit='hour', unit_price_usd=0, source='fixture rate'))
        result = self.attributed([self.member()])
        self.assertTrue(result['known_total_available'])
        self.assertTrue(result['non_model_amount_available'])
        self.assertEqual(result['known_total_usd'], 0)
        self.assertEqual(self.log.path.read_bytes(), before)


    def test_old_nested_complete_zero_and_partial_keep_evidence_coverage(self):
        def legacy_summary(costs):
            result = aggregate_costs(costs)
            result.pop('known_amount_available', None)
            result.pop('known_reference_amount_available', None)
            for evidence in result['evidence_totals'].values():
                evidence.pop('known_amount_available', None)
                evidence.pop('known_reference_amount_available', None)
                evidence.pop('missing_calls', None)
            return result
        for member in (self.member(0, 0), self.member(kind='local'),
                       self.member(100, None), self.member(0, 0, 'reference')):
            leaf = member['cost']
            self.assertEqual(aggregate_costs([legacy_summary([leaf])]), aggregate_costs([leaf]))
        old = legacy_summary([self.member(100, None)['cost'], self.member(0, 0, 'reference')['cost']])
        nested = aggregate_costs([old])
        self.assertIsNone(nested['evidence_totals']['price_estimate']['missing_calls'])
        self.assertIsNone(nested['evidence_totals']['subscription_reference']['missing_calls'])
        self.assertTrue(nested['evidence_totals']['subscription_reference']['known_reference_amount_available'])

    def test_excluded_child_is_not_evidence_of_a_measured_zero(self):
        for kind in ('api', 'reference'):
            for child_usage in ((None, None), (100, 20)):
                with self.subTest(kind=kind, child_usage=child_usage):
                    parent = {**self.member(kind=kind)['cost'], 'call_id': 'parent',
                              'trace_id': 'trace', 'billing_scope': 'inclusive'}
                    child = {**self.member(*child_usage, kind=kind)['cost'], 'call_id': 'child',
                             'trace_id': 'trace', 'parent_call_id': 'parent', 'billing_scope': 'included'}
                    total = aggregate_costs([parent, child])
                    self.assertFalse(total['known_amount_available'])
                    self.assertFalse(total['known_reference_amount_available'])
                    self.assertEqual(total['status'], 'unavailable')
                    self.assertEqual(total['priced_calls'], 0)
                    self.assertEqual(total['missing_calls'], 1)
                    self.assertEqual(total['excluded_calls'], 1)
                    for evidence in total['evidence_totals'].values():
                        self.assertFalse(evidence['known_amount_available'])
                        self.assertFalse(evidence['known_reference_amount_available'])


    def test_legacy_known_zero_plus_unknown_retains_only_provable_billing_side(self):
        def legacy(costs):
            value = aggregate_costs(costs)
            value.pop('known_amount_available', None)
            value.pop('known_reference_amount_available', None)
            for evidence in value['evidence_totals'].values():
                for key in ('known_amount_available', 'known_reference_amount_available', 'missing_calls'):
                    evidence.pop(key, None)
            return value
        for kind in ('api', 'reference'):
            zero, unknown = self.member(0, 0, kind)['cost'], self.member(kind=kind)['cost']
            old = legacy([zero, unknown])
            self.assertEqual(aggregate_costs([old]), aggregate_costs([zero, unknown]))
            field = 'known_reference_amount_available' if kind == 'reference' else 'known_amount_available'
            self.assertTrue(aggregate_costs([old])[field])
            self.assertFalse(aggregate_costs([legacy([unknown, unknown])])[field])
            old['excluded_calls'] = 1
            self.assertFalse(aggregate_costs([old])[field])
        mixed = legacy([self.member(0, 0)['cost'], self.member()['cost'],
                        self.member(0, 0, 'reference')['cost'], self.member(kind='reference')['cost']])
        ambiguous = aggregate_costs([mixed])
        self.assertFalse(ambiguous['known_amount_available'])
        self.assertFalse(ambiguous['known_reference_amount_available'])


if __name__ == '__main__': unittest.main()
