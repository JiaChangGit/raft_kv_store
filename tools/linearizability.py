#!/usr/bin/env python3
"""Linearizability checker for KV histories (docs/LONG_RUN_CHECKS.md section 3); UNKNOWN is never a failed PUT."""
import argparse
import json
import math
from pathlib import Path

def apply(model,sessions,operation):
    name,body=next(iter(operation["operation"].items()))
    if len(body["key"].encode("utf-8"))>256 or (name=="Put" and len(body["value"].encode("utf-8"))>4096):
        return model,sessions,("INVALID_ARGUMENT",None)
    if name=="Get":
        # S3: reads go through ReadIndex, never through the session table, so a
        # retried GET is simply a new read (docs/READ_INDEX.md section 5).
        return model,sessions,("OK",dict(model).get(body["key"]))
    # One remembered request per client: only its latest sequence can be answered
    # again; anything older is rejected without effect (docs/CLIENT_CONTRACT.md).
    client,sequence=operation["client_id"],operation["sequence"]
    command=json.dumps(operation["operation"],sort_keys=True,separators=(",",":"))
    if client in sessions:
        latest,old_command,result=sessions[client]
        if sequence==latest:
            return model,sessions,("OK",result) if old_command==command else ("REQUEST_ID_REUSE",None)
        if sequence<latest:
            return model,sessions,("INVALID_ARGUMENT",None)
    kv=dict(model)
    k=body["key"]
    value=kv.get(k)
    if name=="Put": kv[k]=body["value"]
    elif name=="Delete": kv.pop(k,None)
    elif name!="Get": raise ValueError("unsupported operation")
    table=dict(sessions)
    table[client]=(sequence,command,value)
    return kv,table,("OK",value)

UNCERTAIN={"TIMEOUT_UNKNOWN","STORAGE_ERROR"}

def validate(history):
    if not isinstance(history,list): raise ValueError("history must be a list")
    allowed={"OK","REQUEST_ID_REUSE","INVALID_ARGUMENT","TIMEOUT_UNKNOWN","STORAGE_ERROR","NOT_LEADER"}
    for h in history:
        if not isinstance(h,dict): raise ValueError("history operation must be an object")
        if not isinstance(h.get("status"),str) or h["status"] not in allowed:
            raise ValueError("unknown status")
        for field,bits in (("client_id",128),("sequence",64)):
            if type(h.get(field)) is not int or not 0<=h[field]<2**bits:
                raise ValueError(f"invalid {field}")
        for field in ("invocation_time","response_time"):
            if type(h.get(field)) not in (int,float) or (type(h[field]) is float and not math.isfinite(h[field])):
                raise ValueError(f"invalid time field {field}")
        if h["response_time"]<h["invocation_time"]: raise ValueError("reversed time interval")
        operation=h.get("operation")
        if not isinstance(operation,dict) or len(operation)!=1:
            raise ValueError("operation must have one variant")
        name,body=next(iter(operation.items()))
        expected={"key","value"} if name=="Put" else {"key"}
        if name not in {"Put","Get","Delete"} or not isinstance(body,dict) or set(body)!=expected or any(not isinstance(v,str) for v in body.values()):
            raise ValueError("invalid operation body")
        if h.get("result") is not None and not isinstance(h["result"],str): raise ValueError("invalid result")

def components(operations):
    """Group operations that can affect each other (docs/LONG_RUN_CHECKS.md section 3).

    A write changes its key and its client's session; a read only reads its key.
    Keys written by one client therefore share a group with that client's session.
    """
    parent={}
    def find(x):
        parent.setdefault(x,x)
        while parent[x]!=x:
            parent[x]=parent[parent[x]]
            x=parent[x]
        return x
    for h in operations:
        name,body=next(iter(h["operation"].items()))
        key=find(("key",body["key"]))
        if name!="Get":
            parent[key]=find(("client",h["client_id"]))
    groups={}
    for h in operations:
        body=next(iter(h["operation"].values()))
        groups.setdefault(find(("key",body["key"])),[]).append(h)
    return list(groups.values())

class _Event:
    __slots__=("op","call","prev","next","match")
    def __init__(self,op,call):
        self.op,self.call,self.prev,self.next,self.match=op,call,None,None,None

def _search(operations,budget,cache_limit,reached=None):
    """WGL with Lowe's memo for one group: True, False, or None when the budget ran out.

    Operations are numbered by invocation time; an uncertain one has no return
    event, so it may be placed any time after its call, or never.
    """
    events=[]
    for i,h in enumerate(operations):
        events.append((h["invocation_time"],0,i))
        if h["status"] not in UNCERTAIN:
            events.append((h["response_time"],1,i))
    # Equal times overlap, so a call sorts before a return at the same time.
    events.sort()
    head=_Event(None,True)
    calls=[None]*len(operations)
    last=head
    for _,kind,i in events:
        node=_Event(i,kind==0)
        if kind==0: calls[i]=node
        else: calls[i].match=node
        node.prev,last.next=last,node
        last=node
    def lift(call):
        call.prev.next=call.next
        if call.next: call.next.prev=call.prev
        ret=call.match
        if ret:
            ret.prev.next=ret.next
            if ret.next: ret.next.prev=ret.prev
    def unlift(call):
        ret=call.match
        if ret:
            ret.prev.next=ret
            if ret.next: ret.next.prev=ret
        call.prev.next=call
        if call.next: call.next.prev=call
    definite=sum(h["status"] not in UNCERTAIN for h in operations)
    # The linearized set is every operation below `low` plus the few in `ahead`.
    low,ahead=0,frozenset()
    kv,sessions={},{}
    stack=[]
    seen=set()
    entry=head.next
    while definite:
        if entry is None:
            # A definite operation's return event stays listed until it is placed.
            raise AssertionError("ran past every event with operations left")
        if entry.call:
            h=operations[entry.op]
            budget[0]-=1
            if budget[0]<0:
                return None
            next_kv,next_sessions,result=apply(kv,sessions,h)
            if h["status"] in UNCERTAIN or result==(h["status"],h.get("result")):
                new_low,new_ahead=low,ahead|{entry.op}
                while new_low in new_ahead:
                    new_ahead=new_ahead-{new_low}
                    new_low+=1
                key=(new_low,new_ahead,tuple(sorted(next_kv.items())),tuple(sorted(next_sessions.items())))
                if key not in seen:
                    if len(seen)>=cache_limit:
                        seen.clear()  # the memo only prunes; dropping it costs time, never correctness
                    seen.add(key)
                    stack.append((entry,kv,sessions,low,ahead))
                    kv,sessions,low,ahead=next_kv,next_sessions,new_low,new_ahead
                    if reached is not None and low>reached[0]:
                        reached[0]=low
                    if h["status"] not in UNCERTAIN:
                        definite-=1
                    lift(entry)
                    entry=head.next
                    continue
            entry=entry.next
        else:
            # An operation returned before anything placed it: undo the last choice.
            if not stack:
                return False
            entry,kv,sessions,low,ahead=stack.pop()
            if operations[entry.op]["status"] not in UNCERTAIN:
                definite+=1
            unlift(entry)
            entry=entry.next
    return True

def check(history,max_states=2000000,cache_limit=1000000):
    validate(history)
    operations=[h for h in history if h["status"]!="NOT_LEADER"]
    if not operations:
        return {"status":"INCONCLUSIVE","reason":"no effect-bearing operations; empty histories are mathematically linearizable but provide no execution evidence","states":0,"operation_count":0}
    groups=components(sorted(operations,key=lambda h:h["invocation_time"]))
    budget=[max_states]
    status="PASS"
    report={"operation_count":len(operations),"components":len(groups),"search_limit":max_states}
    # Smallest groups first: a failure there is cheap to find and to read.
    for group in sorted(groups,key=len):
        reached=[0]
        outcome=_search(group,budget,cache_limit,reached)
        if outcome is False:
            keys=sorted({next(iter(h["operation"].values()))["key"] for h in group})
            status="FAIL"
            # The first operation (by invocation time) that no order could place:
            # where to start reading the history.
            stuck=group[min(reached[0],len(group)-1)]
            report["failed_component"]={"keys":keys,"operation_count":len(group),
                "first_unplaced":{k:stuck.get(k) for k in ("client_id","sequence","operation","status","result","invocation_time","response_time")}}
            break
        if outcome is None:
            status="INCONCLUSIVE"
            break
    return {"status":status,"states":min(max_states,max_states-budget[0]),**report}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("history",type=Path)
    p.add_argument("--output",type=Path)
    a=p.parse_args()
    result=check(json.loads(a.history.read_text()))
    text=json.dumps(result,indent=2)
    if a.output: a.output.write_text(text+"\n")
    print(text)
    return 0 if result["status"]=="PASS" else 1

if __name__=="__main__": raise SystemExit(main())
