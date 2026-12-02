import unittest

from server.provider_chat_codec import encode_request, response_json, RequestConversionError, conversion_diagnostic


def call(name='exec',call_id='run'):
    return {'type':'custom_tool_call','call_id':call_id,'name':name,'input':'await work()'}


def output(text='yielded',call_id='run'):
    return {'type':'custom_tool_call_output','call_id':call_id,'output':text}


def encode(items):
    return encode_request({'model':'fixture','input':[{'role':'user','content':'task'},*items]})[0]['messages']


class ChatHistoryTests(unittest.TestCase):
    def test_yield_and_followup_output_in_same_batch_keep_both_results(self):
        messages=encode([call(),output('working'),output('complete')])
        results=[m for m in messages if m['role']=='tool']
        self.assertEqual(len(results),1)
        self.assertEqual(results[0]['content'],'working\n\ncomplete')

    def test_later_notification_stays_after_the_intervening_model_decision(self):
        messages=encode([call(),output('working'),{'role':'assistant','content':'I will wait'},
                         call('wait','wait-1'),output('still running','wait-1'),output('finished')])
        self.assertEqual([m['role'] for m in messages],['system','user','assistant','tool','assistant','tool','user'])
        self.assertEqual(messages[3]['content'],'working')
        self.assertIn('finished',messages[-1]['content'])
        self.assertIn('"type": "tool_followup"',messages[-1]['content'])
        self.assertIn('I will wait',messages[4]['content'])

    def test_followup_images_survive_and_are_not_moved_before_their_observation(self):
        image={'type':'input_image','image_url':'data:image/png;base64,fixture'}
        messages=encode([call(),output(),{'role':'assistant','content':'working'},output([image])])
        self.assertEqual(messages[-1]['role'],'user')
        self.assertEqual(messages[-1]['content'][1]['image_url']['url'],image['image_url'])

    def test_reused_id_is_rejected_instead_of_attaching_an_old_result_to_a_new_call(self):
        with self.assertRaises(RequestConversionError) as caught:
            encode([call(),output('first'),call('wait'),output('possibly old')])
        self.assertEqual(caught.exception.code,'reused_tool_call_id')

    def test_old_notification_is_buffered_until_the_current_parallel_group_completes(self):
        messages=encode([call('start','A'),output('A1','A'),call('left','B'),call('right','C'),
                         output('B1','B'),output('A2','A'),output('C1','C')])
        self.assertEqual([m['role'] for m in messages],['system','user','assistant','tool','assistant','tool','tool','user'])
        self.assertEqual(messages[-2]['content'],'C1')
        self.assertIn('A2',messages[-1]['content'])
        self.assertIn('"arrived_before_results_for": ["C"]',messages[-1]['content'])
        with self.assertRaises(RequestConversionError) as caught:
            encode([call('start','A'),output('A1','A'),call('left','B'),call('right','C'),output('B1','B'),output('A2','A')])
        self.assertEqual(caught.exception.code,'unfinished_tool_calls')

    def test_cross_tool_output_order_and_multimodal_adjacent_parts_are_preserved(self):
        messages=encode([call('a','A'),call('b','B'),output('A1','A'),output('B1','B'),output('A2','A')])
        self.assertEqual([m['content'] for m in messages if m['role']=='tool'],['A1','B1'])
        self.assertIn('A2',messages[-1]['content'])
        image={'type':'input_image','image_url':'data:image/png;base64,fixture'}
        for parts in [('text',[image]),([image],'text')]:
            messages=encode([call(),output(parts[0]),output(parts[1]),output('last')])
            result=next(m['content'] for m in messages if m['role']=='tool')
            self.assertEqual(len([p for p in result if p['type']=='image_url']),1)
            self.assertEqual(len([p for p in result if p['type']=='text']),2)

    def test_missing_calls_and_unfinished_parallel_groups_still_fail(self):
        for items,code in [([output('orphan')],'orphan_tool_result'),
                           ([call()],'unfinished_tool_calls'),
                           ([call(),{'role':'user','content':'next'}],'interrupted_tool_calls')]:
            with self.subTest(code=code),self.assertRaises(RequestConversionError) as caught:
                encode(items)
            self.assertEqual(caught.exception.code,code)

    def test_safe_diagnostics_do_not_echo_call_ids_arguments_or_credentials(self):
        with self.assertRaises(RequestConversionError) as caught:
            encode([output('secret arguments','secret-id')])
        detail=conversion_diagnostic(caught.exception)
        self.assertNotIn('secret',str(detail))
        self.assertNotIn('sk-private',str(conversion_diagnostic(ValueError('sk-private'))))

    def test_missing_provider_ids_do_not_create_reused_call_ids_in_later_requests(self):
        body={'choices':[{'message':{'function_call':{'name':'work','arguments':'{}'}}}]}
        first,second=response_json(body),response_json(body)
        self.assertNotEqual(first['id'],second['id'])
        self.assertNotEqual(first['output'][0]['call_id'],second['output'][0]['call_id'])

if __name__=='__main__':unittest.main()
