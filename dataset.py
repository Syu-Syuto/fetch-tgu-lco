#!/usr/bin/env python3
"""取得結果から空き教室検索用の候補データと差分レポートを作る。"""

from __future__ import annotations


import json
import re
import unicodedata
from collections import Counter
from datetime import datetime, timezone



STANDARD_ROOM = re.compile(r"^[CNSW]\d{3}$")
CLASS_HOUR = re.compile(r"^([月火水木金土])\s*([1-7])$")


def normalize(value: object) -> str:
    return unicodedata.normalize("NFKC", str(value or "")).strip()


def split_legacy(value: object) -> list[str]:
    return [normalize(part) for part in re.split(r"[,，]", str(value or "")) if normalize(part)]


def values(course: dict, list_key: str, legacy_key: str) -> list[str]:
    listed = course.get(list_key)
    if isinstance(listed, list):
        return [normalize(item) for item in listed if normalize(item)]
    return split_legacy(course.get(legacy_key))


def pair_meetings(class_hours: list[str], places: list[str]) -> tuple[list[tuple[str, str]], str | None]:
    if not class_hours or not places:
        return [], "曜日時限または講義室が空欄"
    if len(class_hours) == len(places):
        return list(zip(class_hours, places)), None
    if len(class_hours) == 1:
        return [(class_hours[0], place) for place in places], None
    if len(places) == 1:
        return [(class_hour, places[0]) for class_hour in class_hours], None
    return [], f"曜日時限{len(class_hours)}件と講義室{len(places)}件を対応付けできない"


def parse_grade(value: object) -> int | str:
    text = normalize(value)
    return int(text) if text.isdigit() else text


def convert(raw: dict) -> tuple[dict, dict, list[dict]]:
    output_courses: list[dict] = []
    issues: list[dict] = []
    excluded_rows = 0
    standard_meetings = 0

    for source in raw.get("courses", []):
        class_hours = values(source, "class_hours", "day_period")
        places = values(source, "places", "room")
        standard_places = [place for place in places if STANDARD_ROOM.fullmatch(normalize(place).upper().replace(" ", ""))]
        pairs, pairing_issue = pair_meetings(class_hours, places)
        meetings: list[dict] = []
        reasons: list[str] = []
        if pairing_issue and standard_places:
            reasons.append(pairing_issue)

        for class_hour, place in pairs:
            room = normalize(place).upper().replace(" ", "")
            if not STANDARD_ROOM.fullmatch(room):
                continue
            match = CLASS_HOUR.fullmatch(normalize(class_hour))
            if not match:
                reasons.append(f"対象外または解釈不能な曜日時限: {class_hour}")
                continue
            meetings.append({"day": match.group(1), "period": int(match.group(2)), "room": room})

        # 同じ科目内で重複している組を除く。
        meetings = [dict(item) for item in sorted({tuple(item.items()) for item in meetings})]
        if not meetings:
            excluded_rows += 1
            if reasons:
                issues.append({
                    "courseCode": normalize(source.get("course_code")),
                    "courseName": normalize(source.get("course_name")),
                    "classHours": class_hours,
                    "places": places,
                    "reasons": sorted(set(reasons)),
                })
            continue

        standard_meetings += len(meetings)
        output_courses.append({
            "year": int(source.get("year") or raw.get("metadata", {}).get("year") or 2026),
            "courseCode": normalize(source.get("course_code")),
            "courseName": normalize(source.get("course_name")),
            "grade": parse_grade(source.get("grade")),
            "class": normalize(source.get("class_name")),
            "term": normalize(source.get("term")),
            "meetings": meetings,
            "teacher": normalize(source.get("teacher")),
            "source": "Live Campus One 公開シラバス",
            "subjectId": normalize(source.get("subject_id")),
        })

    rooms = sorted({meeting["room"] for course in output_courses for meeting in course["meetings"]})
    counts = dict(sorted(Counter(room[0] for room in rooms).items()))
    metadata = {
        "year": raw.get("metadata", {}).get("year", 2026),
        "source": raw.get("metadata", {}).get("source"),
        "sourceRetrievedAt": raw.get("metadata", {}).get("retrievedAt"),
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "inputRows": len(raw.get("courses", [])),
        "standardRoomCourseRecords": len(output_courses),
        "standardRoomMeetingRecords": standard_meetings,
        "excludedNonStandardOrUnscheduledRows": excluded_rows,
        "parseIssueCount": len(issues),
        "roomCount": len(rooms),
        "roomsByBuilding": counts,
    }
    return {"metadata": metadata, "courses": output_courses}, {"metadata": metadata, "rooms": rooms}, issues


def occupancy_keys(schedule: dict) -> set[tuple]:
    keys: set[tuple] = set()
    for course in schedule.get("courses", []):
        for meeting in course.get("meetings", []):
            keys.add((
                normalize(course.get("term")), normalize(meeting.get("day")), meeting.get("period"),
                normalize(meeting.get("room")), normalize(course.get("courseCode")), normalize(course.get("class")),
            ))
    return keys


def occupied_slot_keys(schedule: dict) -> set[tuple]:
    return {
        (normalize(course.get("term")), normalize(meeting.get("day")), meeting.get("period"), normalize(meeting.get("room")))
        for course in schedule.get("courses", [])
        for meeting in course.get("meetings", [])
    }


def make_report(old_schedule: dict, old_rooms: dict, new_schedule: dict, new_rooms: dict, issues: list[dict]) -> dict:
    old_room_set = set(old_rooms.get("rooms", []))
    new_room_set = set(new_rooms.get("rooms", []))
    old_occupancy = occupancy_keys(old_schedule)
    new_occupancy = occupancy_keys(new_schedule)
    old_slots = occupied_slot_keys(old_schedule)
    new_slots = occupied_slot_keys(new_schedule)
    return {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "old": old_schedule.get("metadata", {}),
        "new": new_schedule.get("metadata", {}),
        "roomsAdded": sorted(new_room_set - old_room_set),
        "roomsRemoved": sorted(old_room_set - new_room_set),
        "occupancyRecordsAdded": len(new_occupancy - old_occupancy),
        "occupancyRecordsRemoved": len(old_occupancy - new_occupancy),
        "occupiedSlotsAdded": [list(item) for item in sorted(new_slots - old_slots)],
        "occupiedSlotsRemoved": [list(item) for item in sorted(old_slots - new_slots)],
        "parseIssueCount": len(issues),
        "parseIssues": issues,
    }
