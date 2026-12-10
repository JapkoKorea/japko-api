"""상담 채팅.

층을 나눠 둔다. 바깥(라우터·워커)은 service 만 부른다.

    routers/chat.py, routers/admin_chat.py, chat/worker.py
        -> service.py     유스케이스. 트랜잭션과 응답 모양(camelCase)을 맡는다
            -> repository.py  SQL 만. 커서를 받아 쓰고 커밋하지 않는다
            -> responder.py   응답기. 지금은 rule_bot 규칙, 나중에 에이전트가 같은 자리에 들어온다
        schema.py         테이블 생성·컬럼 보강

봇 응답은 한 경로로만 만든다(service.process_reply). API 가 요청 안에서 바로
부르든(inline), 워커가 대기 메시지를 집어 가든(worker) 같은 함수를 지난다.
"""
