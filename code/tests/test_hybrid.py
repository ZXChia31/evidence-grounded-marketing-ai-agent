"""Synthetic tests only: no provider credentials or network access."""
import copy
import unittest
from evidence import Repository, requests
from evaluation.audit import Audit
from hybrid import baseline, candidate, digest, make_payload, GEN, GEN_SCHEMA, JUDGE, JUDGE_SCHEMA, judge_packet, replay_case, protected, valid_reply, select_cases, release_edit

def synthetic(data):
    import json
    return {'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':json.dumps(data)}]}}], 'usageMetadata':{'promptTokenCount':1,'totalTokenCount':2}}

class Hybrid(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.repo=Repository(); cls.audit=Audit()
        cls.addClassCleanup(cls.repo.db.close); cls.addClassCleanup(cls.audit.db.close)
        cls.r=next(r for r in requests() if r['case_id']=='case_161')
        cls.t,cls.c=baseline(cls.r,cls.repo)
    def fixture(self):
        p=self.c.packet; edit='Lead with “Check your usual shoe size before ordering.” Keep the remaining caption and still unchanged.'
        g={'action':'generate','edit':edit,'reason':'Synthetic fixture: test fit guidance.','evidence_ids':[p['base']]}
        jp,label=judge_packet(p,self.c.original,edit)
        j={'choice':label,'reason':'Synthetic comparison fixture only.','evidence_ids':[p['base']]}
        key=digest(p)
        record={'case_id':self.r['case_id'],'packet_digest':key,'baseline_edit':self.c.original,'status':'selected_alternative','generation':{'request_digest':digest(make_payload(GEN,GEN_SCHEMA,p)),'response':synthetic(g)},'judgment':{'request_digest':digest(make_payload(JUDGE,JUDGE_SCHEMA,jp)),'response':synthetic(j)}}
        return key,record
    def test_substantive_replay_and_guard(self):
        key,record=self.fixture(); t=replay_case(self.r,self.repo,self.audit,{key:record})
        self.assertNotEqual(t['row'],self.t['row']); protected(self.t['row'],t['row']); self.audit.check(self.r,t)
        self.assertEqual(t,replay_case(self.r,self.repo,self.audit,{key:record}))
        record['generation']['request_digest']='wrong'
        with self.assertRaises(ValueError): replay_case(self.r,self.repo,self.audit,{key:record})
    def test_retain_and_unseen(self):
        key,record=self.fixture(); record['status']='baseline_selected'
        t=replay_case(self.r,self.repo,self.audit,{key:record}); self.assertEqual(t['row'],self.t['row'])
        self.assertEqual(replay_case(self.r,self.repo,self.audit,{'different':record}),self.t)
    def test_invalid_and_protected(self):
        p=self.c.packet; self.assertFalse(valid_reply({'action':'generate','edit':'test','reason':'test','evidence_ids':['unseen']},p))
        t=copy.deepcopy(self.t['row']);t['unallocated_budget_usd']+=1
        with self.assertRaises(ValueError): protected(self.t['row'],t)
    def test_generation_is_independent_of_original_edit(self):
        p=self.c.packet; self.assertNotIn('existing_treatment',p); self.assertNotIn('selected',p['peer_context'])
        self.assertTrue(p['fixed']); self.assertIn(p['base'],p['eligible_evidence_ids'])
    def test_routing(self):
        result=select_cases([self.r],self.repo,1)
        self.assertEqual(len(result),1); self.assertEqual(result[0][0],1)

    def test_release_time_anchor(self):
        edit,reason=release_edit('Add an icon at 2.5s.','Add an icon beside the sign.')
        self.assertIsNone(edit)
        self.assertEqual(reason,'missing_original_time_anchor')
    def test_release_specific_copy_and_rollout(self):
        self.assertIsNone(release_edit('Overlay one bubble.','Revise the copy to place a symbol first.')[0])
        self.assertIsNone(release_edit('Tighten the crop.','Keep the live creative. Test a variation with a new hook.')[0])
        self.assertIsNotNone(release_edit('Lead with the current opening line.','Revise the copy to “Read the product details first.”')[0])
    def test_release_preservation(self):
        edit,reason=release_edit('Tighten crop on the same model. Keep the full garment visible.','Change visual annotation from a garment on a model to a closer view.')
        self.assertEqual(reason,'constrained_model_edit')
        self.assertIn('Use a closer view.',edit)
        self.assertIn('Keep the full garment visible.',edit)
        self.assertIn('Keep the same model.',edit)
