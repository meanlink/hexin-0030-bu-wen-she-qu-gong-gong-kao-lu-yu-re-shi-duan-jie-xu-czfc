from datetime import date

from domain.calibration_demo import calibration_history

FIRST_DAY = date(2026, 11, 29)
SECOND_DAY = date(2026, 11, 30)
SHIFTS = (
    ("SHIFT-29-AM", FIRST_DAY, 480, 600, "秦榉"),
    ("SHIFT-29-PM", FIRST_DAY, 600, 840, "饶岑"),
    ("SHIFT-30-AM", SECOND_DAY, 480, 600, "饶岑"),
    ("SHIFT-30-PM", SECOND_DAY, 600, 840, "秦榉"),
)


def seed(conn):
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO ovens(code,label,cleanup_floor_min,insulated) VALUES (%s,%s,%s,%s) "
            "ON CONFLICT (code) DO NOTHING",
            (
                ("OV-NORTH", "北灶合用烤箱", 12, True),
                ("OV-SOUTH", "南灶备用烤箱", 10, True),
            ),
        )
        cursor.executemany(
            "INSERT INTO oven_shifts(oven_code,shift_code,work_day,start_min,end_min,steward) "
            "VALUES ('OV-NORTH',%s,%s,%s,%s,%s) ON CONFLICT (shift_code) DO NOTHING",
            SHIFTS,
        )
        cursor.executemany(
            "INSERT INTO calibration_cycles(run_code,oven_code,observed_day,ambient_c,residual_c,target_c,load_trays,"
            "waiting_min,preheat_min) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (run_code) DO NOTHING",
            calibration_history(),
        )
        cursor.executemany(
            "INSERT INTO calibration_cycles(run_code,oven_code,observed_day,ambient_c,residual_c,target_c,load_trays,"
            "waiting_min,preheat_min) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (run_code) DO NOTHING",
            calibration_history("OV-SOUTH", 202631, "DEMO-SOUTH-CAL"),
        )
