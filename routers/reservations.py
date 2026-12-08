import uuid
from datetime import date, datetime, time, timedelta
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from dependencies.auth import get_current_user
from services.mysql_reservation_service import (
    record_status_change,
    save_reservation_mysql,
)
from services.product_catalog import resolve_product_slug
from services.manual_payment_service import list_for_reservations as list_payment_records
from services.change_request_service import (
    ChangeRequestError,
    create_change_request,
    describe_window,
    has_pending_request,
    list_change_requests,
    validate_change_request,
    REASON_MAX_LENGTH,
)
from services.mysql_user_service import _connect, get_user_email
from services.notification_service import (
    notify_cancel_requested,
    notify_reservation_created,
)


router = APIRouter(prefix="/api/reservations", tags=["reservations"])


class ChangeRequestPayload(BaseModel):
    """변경 희망 날짜/시간. 하나만 보내도 된다. 사유는 비워도 된다."""

    tour_date: str | None = None
    tour_start_time: str | None = None
    reason: str | None = Field(default=None, max_length=REASON_MAX_LENGTH)


class RoutePointInput(BaseModel):
    name: str
    lat: float | None = None
    lng: float | None = None
    google_place_id: str | None = None


class ReservationPayload(BaseModel):
    english_name: str
    contact_number: str

    tour_date: str
    tour_start_time: str
    tour_duration: float
    number_of_people: int
    departure: str
    destination: str
    desired_course: str
    service_type: Literal["tour", "transfer"] = "tour"
    season: Literal["winter", "summer", "all_season"] | None = None
    # 정규화/분석 (하위호환: 모두 선택)
    course_id: str | None = None
    # 어느 상품에서 시작한 예약인지. 후기는 이 값으로 상품에 붙는다.
    product_slug: str | None = None
    is_custom: bool = False
    source_channel: Literal["web", "app"] = "web"
    selected_spots: list[RoutePointInput] | None = None

    @field_validator("english_name")
    @classmethod
    def _name_not_blank(cls, value: str) -> str:
        name = (value or "").strip()
        if not name:
            raise ValueError("예약자 이름을 입력해 주세요.")
        return name

    @field_validator("contact_number")
    @classmethod
    def _contact_usable(cls, value: str) -> str:
        """연락처는 비어 있으면 안 된다.

        예약 확정·변경을 알릴 수단이 이 번호뿐이라, 빈 값으로 들어오면
        나중에 연락할 방법이 없다. 컬럼이 NOT NULL 이어도 빈 문자열은
        통과하므로 여기서 막는다.

        국가번호나 하이픈 표기는 사람마다 달라 형식은 강제하지 않고
        숫자 개수만 본다.
        """
        contact = (value or "").strip()
        digits = "".join(ch for ch in contact if ch.isdigit())
        if not digits:
            raise ValueError("연락처를 입력해 주세요.")
        if len(digits) < 9:
            raise ValueError("연락처를 다시 확인해 주세요.")
        return contact


def _user_exists(user_id: str) -> bool:
    conn = _connect()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT id FROM users WHERE id = %s LIMIT 1", (user_id,))
            return cursor.fetchone() is not None
    finally:
        conn.close()


def _serialize_row(row: dict[str, Any]) -> dict[str, Any]:
    result = dict(row)
    for key in ("created_at", "updated_at", "payment_updated_at"):
        value = result.get(key)
        if isinstance(value, datetime):
            result[key] = value.isoformat()

    # MySQL TIME 은 드라이버가 timedelta 로 준다. 그대로 내보내면 초 단위 숫자
    # (09:00 -> 32400)가 화면에 그대로 찍힌다.
    for key in ("tour_start_time",):
        value = result.get(key)
        if isinstance(value, timedelta):
            total = int(value.total_seconds())
            result[key] = f"{total // 3600:02d}:{(total % 3600) // 60:02d}"
        elif isinstance(value, time):
            result[key] = value.strftime("%H:%M")

    for key in ("tour_date",):
        value = result.get(key)
        if isinstance(value, datetime):
            result[key] = value.date().isoformat()
        elif isinstance(value, date):
            result[key] = value.isoformat()

    return result


def _with_payment_record(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """예약에 최신 결제 기록(수단, 주문번호)을 붙인다.

    화면이 보여줄 단계가 결제 수단에 따라 갈린다. 스마트스토어는 주문번호가
    있으면 대조할 근거가 있어 바로 "예약 진행중"이고, 계좌이체는 통장을
    봐야 하므로 "입금 확인중"에 머문다.
    """
    records = list_payment_records([r["reservation_number"] for r in rows])
    for row in rows:
        record = records.get(row["reservation_number"])
        row["payment_channel"] = record.get("channel") if record else None
        row["payment_order_no"] = record.get("external_order_no") if record else None
    return rows


def _with_change_window(row: dict[str, Any]) -> dict[str, Any]:
    """예약에 변경 가능 여부를 붙여 준다.

    프론트가 날짜 계산을 다시 구현하면 서버 판정과 어긋나므로,
    화면은 이 값만 보고 버튼을 열고 닫는다.
    """
    row["change_window"] = describe_window(row.get("tour_date"))
    return row


def _course_exists(course_id: str) -> bool:
    conn = _connect()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT 1 FROM courses WHERE id = %s LIMIT 1", (course_id,))
            return cursor.fetchone() is not None
    finally:
        conn.close()


def _find_reservation(user_id: str, reservation_number: str):
    conn = _connect()
    try:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT reservation_number, status, payment_status,
                       tour_date, tour_start_time, service_type
                FROM reservations
                WHERE user_id = %s AND reservation_number = %s
                LIMIT 1
                """,
                (user_id, reservation_number),
            )
            return cursor.fetchone()
    finally:
        conn.close()


@router.post("")
async def create_reservation(
    payload: ReservationPayload,
    background_tasks: BackgroundTasks,
    current_user: dict[str, Any] = Depends(get_current_user),
):
    user_id = str(current_user.get("user_id") or "").strip()
    if not _user_exists(user_id):
        raise HTTPException(status_code=404, detail="User not found")

    if payload.service_type == "transfer" and payload.season is not None:
        raise HTTPException(status_code=400, detail="송영서비스는 season 값을 받을 수 없습니다")

    # course_id 는 courses 를 참조한다. 없는 값이 오면 INSERT 가 외래키에서
    # 터져 500 이 되므로, 여기서 걸러 무엇이 잘못됐는지 알려 준다.
    if payload.course_id and not _course_exists(payload.course_id):
        raise HTTPException(status_code=400, detail=f"알 수 없는 코스입니다: {payload.course_id}")

    reservation_number = str(uuid.uuid4())
    record = {
        "pk": user_id,
        "englishName": payload.english_name,
        "phoneNumber": payload.contact_number,
        "tourDate": payload.tour_date,
        "tourStartTime": payload.tour_start_time,
        "tourDuration": payload.tour_duration,
        "numberOfPeople": payload.number_of_people,
        "departure": payload.departure,
        "destination": payload.destination,
        "tourCourse": payload.desired_course,
        "reservationNumber": reservation_number,
        "status": "pending",
        "serviceType": payload.service_type,
        "season": payload.season,
        "courseId": payload.course_id,
        # 앱·챗 예약은 상품을 실어 보내지 않는다. 그래도 후기를 남길 수 있도록
        # 시즌과 코스로 되짚는다.
        "productSlug": payload.product_slug
        or resolve_product_slug(
            course_id=payload.course_id,
            season=payload.season,
            tour_date=payload.tour_date,
        ),
        "isCustom": payload.is_custom,
        "sourceChannel": payload.source_channel,
        "selectedSpots": [spot.model_dump() for spot in (payload.selected_spots or [])],
    }
    save_reservation_mysql(record)

    # 알림은 응답을 보낸 뒤에 보낸다. 메일 서버가 느리다고 해서 예약 화면이
    # 같이 느려질 이유가 없고, 실패해도 예약은 이미 저장돼 있다.
    background_tasks.add_task(
        notify_reservation_created,
        {
            "reservation_number": reservation_number,
            "english_name": payload.english_name,
            "contact_number": payload.contact_number,
            "tour_date": str(payload.tour_date),
            "tour_start_time": str(payload.tour_start_time or ""),
            "number_of_people": payload.number_of_people,
            "tour_course": payload.desired_course,
            "departure": payload.departure,
            "destination": payload.destination,
        },
        get_user_email(user_id),
    )

    return {"message": "Reservation successful", "reservationNumber": reservation_number}


@router.get("")
async def list_reservations(
    reservation_number: str | None = None,
    current_user: dict[str, Any] = Depends(get_current_user),
):
    user_id = str(current_user.get("user_id") or "").strip()
    if not _user_exists(user_id):
        raise HTTPException(status_code=404, detail="User not found")

    conn = _connect()
    try:
        with conn.cursor() as cursor:
            if reservation_number:
                cursor.execute(
                    """
                    SELECT reservation_number, status, english_name, contact_number,
                           tour_date, tour_start_time, tour_duration_hours, number_of_people,
                           departure, destination, desired_course,
                           service_type, season, course_id, product_slug,
                           payment_status, payment_amount_krw, payment_updated_at,
                           created_at, updated_at
                    FROM reservations
                    WHERE user_id = %s AND reservation_number = %s
                    LIMIT 1
                    """,
                    (user_id, reservation_number),
                )
                reservation = cursor.fetchone()
                if not reservation:
                    raise HTTPException(status_code=404, detail="Reservation not found")
                return {
                    "reservations": _with_payment_record(
                        [_with_change_window(_serialize_row(reservation))]
                    )
                }

            # 다가오는 투어를 날짜 오름차순으로 먼저, 지난 투어는 최신순으로 뒤에.
            # 등록순으로 주면 재방문 고객이 "다음 투어가 언제인지"를 목록에서 못 찾는다.
            cursor.execute(
                """
                SELECT reservation_number, status, english_name, contact_number,
                       tour_date, tour_start_time, tour_duration_hours, number_of_people,
                       departure, destination, desired_course,
                       service_type, season, course_id, product_slug,
                       payment_status, payment_amount_krw, payment_updated_at,
                       created_at, updated_at
                FROM reservations
                WHERE user_id = %s
                ORDER BY (tour_date >= CURDATE()) DESC,
                         CASE WHEN tour_date >= CURDATE() THEN tour_date END ASC,
                         tour_date DESC,
                         created_at DESC
                """,
                (user_id,),
            )
            rows = cursor.fetchall()
            return {
                "reservations": _with_payment_record(
                    [_with_change_window(_serialize_row(row)) for row in rows]
                )
            }
    finally:
        conn.close()


@router.patch("/{reservation_number}/cancel")
async def request_cancel_reservation(
    reservation_number: str,
    background_tasks: BackgroundTasks,
    current_user: dict[str, Any] = Depends(get_current_user),
):
    user_id = str(current_user.get("user_id") or "").strip()
    if not _user_exists(user_id):
        raise HTTPException(status_code=404, detail="User not found")

    reservation = _find_reservation(user_id, reservation_number)
    if not reservation:
        raise HTTPException(status_code=404, detail="Reservation not found")

    current_status = reservation.get("status")
    if current_status in {"cancelled", "rejected", "completed"}:
        raise HTTPException(status_code=400, detail="현재 상태에서는 취소 요청을 진행할 수 없습니다")

    # 취소는 결제·결제취소를 건드리지 않는다. 결제가 아직 라이브가 아니어서
    # 의도적으로 떼어 둔 상태다. 환불 규칙(refund_service)은 그대로 두고,
    # 결제를 붙일 때 여기서 호출한다(docs/RESERVATION_CHANGE_PLAN.md 9장).
    refund_result: dict[str, Any] = {"refunded": False, "reason": "payment_not_connected", "amount": 0}

    conn = _connect()
    try:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                UPDATE reservations
                SET status = %s
                WHERE user_id = %s AND reservation_number = %s
                """,
                ("cancelled", user_id, reservation_number),
            )
            record_status_change(
                cursor,
                reservation_number,
                current_status,
                "cancelled",
                changed_by=user_id,
                reason=f"user_cancel/{refund_result.get('reason')}",
            )
        conn.commit()
    finally:
        conn.close()

    # 취소는 운영자가 차량과 일정을 다시 잡아야 하는 일이다. 알아서 /admin 을
    # 열어 보기를 기대하지 말고 알린다.
    background_tasks.add_task(notify_cancel_requested, reservation)

    return {
        "message": "취소 요청이 접수되었습니다",
        "reservationNumber": reservation_number,
        "status": "cancelled",
        "refund": refund_result,
    }


@router.post("/{reservation_number}/change-requests")
async def request_reservation_change(
    reservation_number: str,
    payload: ChangeRequestPayload,
    current_user: dict[str, Any] = Depends(get_current_user),
):
    """예약 변경을 신청한다.

    즉시 반영하지 않는다. 약관상 변경은 "신청"이며, 배차 확인 후
    운영자가 처리한다. 요청은 reservation_change_requests 에 쌓인다.
    """
    user_id = str(current_user.get("user_id") or "").strip()
    if not _user_exists(user_id):
        raise HTTPException(status_code=404, detail="User not found")

    reservation = _find_reservation(user_id, reservation_number)
    if not reservation:
        raise HTTPException(status_code=404, detail="Reservation not found")

    if has_pending_request(reservation_number):
        raise HTTPException(
            status_code=409,
            detail="이미 처리 대기 중인 변경 요청이 있습니다. 처리 후 다시 신청해 주세요.",
        )

    try:
        normalized = validate_change_request(
            reservation,
            payload.tour_date,
            payload.tour_start_time,
        )
    except ChangeRequestError as error:
        # 기한이 지난 경우와 상태 문제는 409, 입력 오류는 400 으로 구분한다.
        status_code = 409 if error.code in {"inactive", "not_changeable", "date_window_closed", "time_window_closed"} else 400
        raise HTTPException(status_code=status_code, detail=error.message) from error

    request_id = create_change_request(
        reservation_number=reservation_number,
        user_id=user_id,
        normalized=normalized,
        reason=payload.reason,
    )

    return {
        "message": "변경 요청이 접수되었습니다. 확인 후 안내드리겠습니다.",
        "requestId": request_id,
        "reservationNumber": reservation_number,
        "requestType": normalized["request_type"],
    }


@router.get("/{reservation_number}/change-requests")
async def get_reservation_change_requests(
    reservation_number: str,
    current_user: dict[str, Any] = Depends(get_current_user),
):
    """이 예약에 대해 내가 넣은 변경 요청 목록."""
    user_id = str(current_user.get("user_id") or "").strip()
    reservation = _find_reservation(user_id, reservation_number)
    if not reservation:
        raise HTTPException(status_code=404, detail="Reservation not found")

    return {"requests": list_change_requests(user_id, reservation_number)}
