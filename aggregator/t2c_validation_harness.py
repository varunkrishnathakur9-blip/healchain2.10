import json, os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))
from aggregation.aggregator import _validate_aggregation_weights
from config.curve import G
from crypto.bsgs import recover_discrete_log
from crypto.ndd_fe import ndd_fe_decrypt_sparse

fixture_path=os.path.join(tempfile.gettempdir(),"healchain_t2_sparse_fixture.json")
fixture=json.load(open(fixture_path,encoding="utf-8"))
subs=[]
for p in fixture["submissions"]:
    subs.append({"protocol_version":p["protocolVersion"],"ctr":p["ctr"],"total_size":p["totalSize"],"nonzero_indices":p["nonzeroIndices"],"base_mask":p["baseMask"],"ciphertext":p["values"]})

def decrypt(s,w):
    ctr=s[0].get("ctr",9) if s else 9
    return ndd_fe_decrypt_sparse(sparse_submissions=s,weights=w,sk_agg=fixture["skA"],ctr=ctr)

phase=sys.argv[1] if len(sys.argv)>1 else "validation"
if phase=="bsgs-small":
    for x in [0,1,-1,123,-456]:
        print("start",x,flush=True); got=recover_discrete_log(x*G); print("result",x,got,got==x,flush=True)
elif phase=="bsgs-boundary":
    for x in [10_000_000_000,-10_000_000_000,10_000_000_001,-10_000_000_001]:
        print("start",x,flush=True)
        try: got=recover_discrete_log(x*G); print("result",x,got,got==x,flush=True)
        except Exception as e: print("rejected",x,type(e).__name__,str(e),flush=True)
elif phase=="validation":
    one=subs[0].copy(); dup={**one,"nonzero_indices":[one["nonzero_indices"][0]]*2,"ciphertext":[one["ciphertext"][0]]*2}
    dup2={**dup,"ciphertext":[one["ciphertext"][0],one["ciphertext"][1]]}
    for label,s,w in [("duplicate_same",[dup],[1]),("duplicate_different",[dup2],[1]),("same_dims",subs,[1,1]),
      ("smaller_dim",[subs[0],{**subs[1],"total_size":4}],[1,1]),("larger_dim",[subs[0],{**subs[1],"total_size":6}],[1,1]),
      ("zero_weight_dim_mismatch",[subs[0],{**subs[1],"total_size":6}],[1,0]),
      ("first_zero_weight_dim_mismatch",[{**subs[0],"total_size":6},subs[1]],[0,1]),
      ("counter_match",subs,[1,1]),("counter_mismatch",[subs[0],{**subs[1],"ctr":8}],[1,1]),
      ("counter_negative",[{**subs[0],"ctr":-1}],[1]),("protocol_mismatch",[subs[0],{**subs[1],"protocol_version":"bad"}],[1,1]),
      ("missing_base_mask",[{k:v for k,v in subs[0].items() if k!="base_mask"}],[1]),
      ("bad_index",[{**subs[0],"nonzero_indices":[5,2]}],[1]),
      ("duplicate_list_length",[{**subs[0],"nonzero_indices":[0]}],[1])]:
        print("start",label,flush=True)
        try:
            ix,pts,size=decrypt(s,w)
            vals=[recover_discrete_log(p) for p in pts] if label.startswith("duplicate") else None
            print(label,{"accepted":True,"indices":ix,"values":vals,"point_count":len(pts),"size":size},flush=True)
        except Exception as e: print(label,{"accepted":False,"error":type(e).__name__,"message":str(e)},flush=True)
    missing=[dict(subs[0])];missing[0].pop("ctr")
    try: decrypt(missing,[1]); print("missing_counter accepted",flush=True)
    except Exception as e: print("missing_counter rejected",type(e).__name__,str(e),flush=True)
    for name,w in [("positive",[2,3]),("zero_member",[2,0]),("negative",[2,-1]),("zero_sum",[0,0]),("bad_type",[2,"x"]),("bool",[True,1]),("huge",[10**6,1])]:
        try: print("weight",name,_validate_aggregation_weights(w,len(w)),flush=True)
        except Exception as e: print("weight",name,"rejected",type(e).__name__,str(e),flush=True)
elif phase=="privacy":
    # Miner 1's coordinate 0 is a singleton contributor in the fixture; same actual decrypt path.
    print("start singleton coordinate",flush=True)
    ix,pts,size=decrypt([subs[0]],[1])
    vals=[recover_discrete_log(p) for p in pts]
    print("singleton recovered",{"indices":ix,"values":vals,"source_plaintext_coordinate0":-2},flush=True)
elif phase=="collector-path":
    from aggregation.collector import collect_and_validate_submissions
    from ecdsa import SigningKey, NIST256p, util
    import hashlib
    signer=SigningKey.generate(curve=NIST256p)
    vk=signer.verifying_key
    miner_pk=f"{int.from_bytes(vk.to_string()[:32],'big'):064x},{int.from_bytes(vk.to_string()[32:],'big'):064x}"
    base=fixture["submissions"][0]
    def run(indices,values,label):
        payload={"format":"sparse","protocolVersion":"nddfe_sparse_v1","ctr":9,"totalSize":5,"nonzeroIndices":indices,"values":values,"baseMask":base["baseMask"]}
        canonical=json.dumps(payload,sort_keys=True,separators=(",",":"))
        score="0x"+"11"*32
        msg=f"T2-SYNTHETIC|{canonical}|{score}|{miner_pk}"
        sig=signer.sign_deterministic(msg.encode(),hashfunc=hashlib.sha256,sigencode=util.sigencode_der)
        sub={"taskID":"T2-SYNTHETIC","format":"sparse","ciphertext":payload,"ciphertext_concat":canonical,"scoreCommit":score,"miner_pk":miner_pk,"signature":sig.hex(),"message":msg}
        try:
            valid=collect_and_validate_submissions(submissions=[sub],task_id="T2-SYNTHETIC",min_participants=1)
            print(label,"accepted",len(valid),flush=True)
        except Exception as e: print(label,"rejected",type(e).__name__,str(e),flush=True)
    run([base["nonzeroIndices"][0]]*2,[base["values"][0]]*2,"collector_duplicate")
else: raise SystemExit("phase must be bsgs-small, bsgs-boundary, validation, or privacy")
