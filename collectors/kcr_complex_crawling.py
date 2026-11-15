"""Minimal KCR complex/area collector for V2.

This module is a NEW adapter based on the supplied pure parser and source URL;
legacy kcr_complex_crawling.py source was NOT provided, so no parity claim.
Always exercise one or two IDs with --dry-run before --apply.
"""
from __future__ import annotations

import argparse
import json
import re
import uuid
from datetime import datetime,timezone

import requests

from .kcr_parsers import PARSER_VERSION,parse_kcr_complex_html
from .v2_store import db_connect,require_write_permission,store_payload

URL='https://land.jejukcr.com/offer'
HEADERS={'User-Agent':'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'}


def fetch_complex(session,apt_idx,area_code):
    params={'type':'apt_info','cateid_group':'0000','trades[]':'all',
            'areaid':'001503','areaid2':area_code,'apt_idx':apt_idx,
            'cateids[]':['000000','000007']}
    response=session.get(URL,params=params,headers=HEADERS,timeout=20)
    response.raise_for_status()
    data=parse_kcr_complex_html(response.text,apt_idx)
    return data,response.text,response.url


def apply_complex(parsed,html,url):
    require_write_permission()
    apt_idx=parsed['kcr_apt_idx']
    now=datetime.now(timezone.utc)
    with db_connect() as conn:
        payload_id=store_payload(conn,raw_body=html,raw_json={
            'kcr_apt_idx':apt_idx,'complex_name':parsed['complex_name'],
            'area_types_complete':parsed['area_types_complete']},
            source_uri=url,fetched_at=now)
        complex_id=conn.execute("""
            INSERT INTO v2.complex(primary_kcr_apt_idx,name,address,region_code)
            VALUES(%s,%s,%s,'50110')
            ON CONFLICT(primary_kcr_apt_idx) DO UPDATE SET
              name=COALESCE(EXCLUDED.name,v2.complex.name),
              address=COALESCE(EXCLUDED.address,v2.complex.address)
            RETURNING id
        """,(apt_idx,parsed['complex_name'],parsed.get('representative_address'))).fetchone()['id']
        digest=__import__('hashlib').sha256(html.encode('utf-8')).hexdigest()
        conn.execute("""
            INSERT INTO v2.complex_source_profile(
              provider,source_complex_id,source_snapshot_key,complex_id,
              name,address,approval_year,payload_id,fetched_at,verification_status)
            VALUES('KCR',%s,%s,%s,%s,%s,%s,%s,%s,'SOURCE_OBSERVED')
            ON CONFLICT(provider,source_complex_id,source_snapshot_key) DO NOTHING
        """,(apt_idx,digest,complex_id,parsed['complex_name'],parsed.get('representative_address'),
              (int(parsed['approval_date'][:4]) if (parsed.get('approval_date') or '')[:4].isdigit() else None),
              payload_id,now))
        inserted=0
        # A partial parsed page must never delete preexisting verified area types.
        if parsed.get('area_types_complete'):
            for area in parsed.get('area_types') or []:
                area_id=area.get('kcr_area_id')
                if not area_id:
                    continue
                verified = bool(area.get('exclusive_area') and area.get('exclusive_area')>0)
                conn.execute("""
                    INSERT INTO v2.complex_area_type(
                      provider,source_complex_id,source_area_id,area_name,
                      exclusive_area_m2,supply_area_m2,verification_basis,payload_id)
                    VALUES('KCR',%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT(provider,source_complex_id,source_area_id)
                      WHERE source_area_id IS NOT NULL DO UPDATE SET
                        area_name=EXCLUDED.area_name,
                        exclusive_area_m2=COALESCE(EXCLUDED.exclusive_area_m2,v2.complex_area_type.exclusive_area_m2),
                        supply_area_m2=COALESCE(EXCLUDED.supply_area_m2,v2.complex_area_type.supply_area_m2),
                        verification_basis=CASE
                          WHEN EXCLUDED.verification_basis='KCR_AREA_TYPE' THEN 'KCR_AREA_TYPE'
                          ELSE v2.complex_area_type.verification_basis END,
                        payload_id=EXCLUDED.payload_id
                """,(apt_idx,area_id,area.get('area_name'),area.get('exclusive_area'),
                      area.get('supply_area'),'KCR_AREA_TYPE' if verified else 'UNKNOWN',payload_id))
                inserted+=1
        conn.commit()
    return {'complex_id':complex_id,'saved_area_types':inserted}


def main(argv=None):
    p=argparse.ArgumentParser(description='제주교차로 단지/면적형 V2 수집; 기본은 조회만')
    p.add_argument('--apt-idx',required=True)
    p.add_argument('--area-code',required=True)
    p.add_argument('--apply',action='store_true')
    args=p.parse_args(argv)
    if not re.fullmatch(r'\d{5,15}',args.apt_idx) or not re.fullmatch(r'\d{3}',args.area_code):
        p.error('단지번호/지역코드 형식 오류')
    if args.apply: require_write_permission()
    data,html,url=fetch_complex(requests.Session(),args.apt_idx,args.area_code)
    output={k:v for k,v in data.items() if k not in ('area_types',)}
    output['parsed_area_type_count']=len(data.get('area_types') or [])
    output['mode']='APPLY' if args.apply else 'DRY_RUN'
    if args.apply: output['saved']=apply_complex(data,html,url)
    print(json.dumps(output,ensure_ascii=False,indent=2,default=str))
    return output


if __name__=='__main__': main()
