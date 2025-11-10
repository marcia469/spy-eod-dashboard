# backend.py
from flask import Flask, jsonify, request, render_template
import mysql.connector
import datetime
from decimal import Decimal
from datetime import timedelta

app = Flask(__name__, template_folder="templates")
# add volatile flat days to classification
def get_connection():
    return mysql.connector.connect(
        host="alpine-vbam-prod.c7wvpkbyvjzb.us-east-1.rds.amazonaws.com",
        user="cmarcia",
        password="TyrEEk10^^^",
        database="auctionResearch"
    )

# --- Serve HTML Dashboard ---
@app.route("/")
def index():
    return render_template("index.html")


# --- API Endpoint ---
@app.route("/api/data")
def get_data():
    date = request.args.get("date", "2025-10-21")
    
    # First get prev_close for this date
    prev_close_query = """
        SELECT AVG(prev_close) as prev_close
        FROM t_report_twap_imbalance_analysis
        WHERE business_date = %s
          AND UPPER(ticker) = 'SPY'
    """
    
    conn = get_connection()
    cur = conn.cursor(dictionary=True)
    
    # Get prev_close
    cur.execute(prev_close_query, (date,))
    prev_close_result = cur.fetchone()
    prev_close = float(prev_close_result['prev_close']) if prev_close_result and prev_close_result['prev_close'] else None
    
    # Get main data
    query = """
        SELECT 
            business_date,
            snap_time,
            'SPY' AS ticker,
            trade_price AS spy_price,
            NULL AS spy_net_imbalance
        FROM t_trade_price_snaps
        WHERE business_date = %s
          AND ticker = 'SPY'
          AND snap_time BETWEEN '08:30:00' AND '13:59:59'
          AND SECOND(snap_time) = 0
        UNION ALL
        SELECT 
            business_date,
            snap_time,
            'SPY' AS ticker,
            spy_price,
            spy_net_imbalance
        FROM t_report_consolidated_imbalances_summary
        WHERE business_date = %s
          AND snap_time > '13:59:59'
        ORDER BY snap_time;
    """

    cur.execute(query, (date, date))
    rows = cur.fetchall()
    cur.close()
    conn.close()

    for r in rows:
        # Clean up snap_time
        val = r.get("snap_time")
        if isinstance(val, timedelta):
            total_seconds = int(val.total_seconds())
            hours = total_seconds // 3600
            minutes = (total_seconds % 3600) // 60
            seconds = total_seconds % 60
            r["snap_time"] = f"{hours:02d}:{minutes:02d}:{seconds:02d}"
        elif hasattr(val, "strftime"):
            r["snap_time"] = val.strftime("%H:%M:%S")
        elif val is not None:
            r["snap_time"] = str(val)

        # Clean up business_date
        try:
            r["business_date"] = r["business_date"].strftime("%Y-%m-%d")
        except Exception:
            r["business_date"] = str(r["business_date"])[:10]
    
    # Return data with prev_close
    return jsonify({
        "data": rows,
        "prev_close": prev_close,
        "business_date": date
    })


@app.route("/api/classifications")
def get_classifications():
    query = """
    -- ===============================================================
-- COMBINED MARKET CLASSIFICATION + INTRADAY VOLATILITY FLAG
-- ===============================================================

WITH prev AS (
    SELECT
        business_date,
        AVG(prev_close) AS prev_close
    FROM auctionResearch.t_report_twap_imbalance_analysis
    WHERE UPPER(ticker) = 'SPY'
    GROUP BY business_date
),

piv AS (
    SELECT
        a.business_date,
        MAX(CASE WHEN snap_time = '14:00:00' THEN spy_net_imbalance END) AS spy_200,
        MAX(CASE WHEN snap_time = '14:45:00' THEN spy_net_imbalance END) AS spy_245,
        MAX(CASE WHEN snap_time = '15:30:00' THEN spy_net_imbalance END) AS spy_330,
        MAX(CASE WHEN snap_time = '15:50:00' THEN spy_net_imbalance END) AS spy_350,
        MAX(CASE WHEN snap_time = '14:00:00' THEN spy_price END) AS px_200,
        MAX(CASE WHEN snap_time = '14:45:00' THEN spy_price END) AS px_245,
        MAX(CASE WHEN snap_time = '15:30:00' THEN spy_price END) AS px_330,
        MAX(CASE WHEN snap_time = '15:50:00' THEN spy_price END) AS px_350
    FROM auctionResearch.t_report_consolidated_imbalances_summary a
    WHERE UPPER(spy_universe) = 'SPY'
    GROUP BY a.business_date
),

joined AS (
    SELECT p.*, v.prev_close
    FROM piv p
    LEFT JOIN prev v USING (business_date)
),

base AS (
    SELECT
        business_date,
        prev_close,
        ROUND((px_245 - prev_close)/NULLIF(prev_close,0),6) AS early_ret,
        CASE
            WHEN (px_245 - prev_close)/prev_close > 0.007  THEN 'UP'
            WHEN (px_245 - prev_close)/prev_close < -0.007 THEN 'DWN'
            ELSE 'FLAT'
        END AS early_mkt,
        CASE WHEN spy_245 >= 0 THEN 'BUY' ELSE 'SELL' END AS early_imb_dir,
        CASE WHEN ABS(spy_245) >= 500000000 THEN 'BIG' ELSE 'MOD' END AS early_imb_size,

        ROUND((px_330 - prev_close)/NULLIF(prev_close,0),6) AS mid_ret,
        CASE
            WHEN (px_330 - prev_close)/prev_close > 0.007  THEN 'UP'
            WHEN (px_330 - prev_close)/prev_close < -0.007 THEN 'DWN'
            ELSE 'FLAT'
        END AS mid_mkt,
        CASE WHEN spy_330 >= 0 THEN 'BUY' ELSE 'SELL' END AS mid_imb_dir,
        CASE WHEN ABS(spy_330) >= 500000000 THEN 'BIG' ELSE 'MOD' END AS mid_imb_size,

        ROUND((px_350 - prev_close)/NULLIF(prev_close,0),6) AS late_ret,
        CASE
            WHEN (px_350 - prev_close)/prev_close > 0.007  THEN 'UP'
            WHEN (px_350 - prev_close)/prev_close < -0.007 THEN 'DWN'
            ELSE 'FLAT'
        END AS late_mkt,
        CASE WHEN spy_350 >= 0 THEN 'BUY' ELSE 'SELL' END AS late_imb_dir,
        CASE WHEN ABS(spy_350) >= 500000000 THEN 'BIG' ELSE 'MOD' END AS late_imb_size,

        ROUND((px_245 - prev_close)/NULLIF(prev_close,0)*100,2) AS early_pct_move,
        ROUND((px_330 - prev_close)/NULLIF(prev_close,0)*100,2) AS mid_pct_move,
        ROUND((px_350 - prev_close)/NULLIF(prev_close,0)*100,2) AS late_pct_move,

        ROUND(spy_245/1e9,2) AS early_imb_bil,
        ROUND(spy_330/1e9,2) AS mid_imb_bil,
        ROUND(spy_350/1e9,2) AS late_imb_bil,
        ROUND((spy_330 - spy_245)/1e9,2) AS delta_early_mid_bil,
        ROUND((spy_350 - spy_330)/1e9,2) AS delta_mid_late_bil
    FROM joined
),

classified AS (
    SELECT
        business_date,
        prev_close,
        early_mkt, mid_mkt, late_mkt,
        early_imb_dir, mid_imb_dir, late_imb_dir,
        early_imb_size, mid_imb_size, late_imb_size,

        CONCAT(early_mkt, '_', early_imb_dir, '_', early_imb_size) AS early_class,
        CONCAT(mid_mkt,   '_', mid_imb_dir,   '_', mid_imb_size)   AS mid_class,
        CONCAT(late_mkt,  '_', late_imb_dir,  '_', late_imb_size)  AS late_class,

        CASE
            WHEN early_mkt = mid_mkt AND early_imb_dir = mid_imb_dir AND early_imb_size = mid_imb_size THEN 'STABLE'
            WHEN early_imb_dir <> mid_imb_dir THEN 'IMB_FLIP'
            WHEN early_imb_size='MOD' AND mid_imb_size='BIG' THEN 'INTENSIFIED'
            WHEN early_imb_size='BIG' AND mid_imb_size='MOD' THEN 'EASED'
            WHEN early_mkt <> mid_mkt AND early_imb_dir = mid_imb_dir THEN 'MKT_REVERSAL'
            WHEN early_mkt <> mid_mkt AND early_imb_dir <> mid_imb_dir THEN 'DOUBLE_FLIP'
            ELSE 'OTHER'
        END AS evol_early_mid,

        CASE
            WHEN mid_mkt = late_mkt AND mid_imb_dir = late_imb_dir AND mid_imb_size = late_imb_size THEN 'STABLE'
            WHEN mid_imb_dir <> late_imb_dir THEN 'IMB_FLIP'
            WHEN mid_imb_size='MOD' AND late_imb_size='BIG' THEN 'INTENSIFIED'
            WHEN mid_imb_size='BIG' AND late_imb_size='MOD' THEN 'EASED'
            WHEN mid_mkt <> late_mkt AND mid_imb_dir = late_imb_dir THEN 'MKT_REVERSAL'
            WHEN mid_mkt <> late_mkt AND mid_imb_dir <> late_imb_dir THEN 'DOUBLE_FLIP'
            ELSE 'OTHER'
        END AS evol_mid_late,

        early_pct_move, mid_pct_move, late_pct_move,
        early_imb_bil, mid_imb_bil, late_imb_bil,
        delta_early_mid_bil, delta_mid_late_bil
    FROM base
),

with_calendar AS (
    SELECT c.*, 
           COALESCE(cf.is_month_end, 0) as is_month_end, 
           COALESCE(cf.is_fed_day, 0) as is_fed_day, 
           COALESCE(cf.is_quarterly, 0) as is_quarterly,
           COALESCE(cf.is_russell, 0) as is_russell, 
           COALESCE(cf.is_msci, 0) as is_msci, 
           COALESCE(cf.is_non_quarterly_expiry, 0) as is_non_quarterly_expiry, 
           cf.notes
    FROM classified c
    LEFT JOIN sandbox.calendar_flag cf USING (business_date)
),

flat_labeled AS (
    SELECT
        w.*,
        CASE
            WHEN w.early_mkt = 'FLAT' AND w.mid_mkt = 'FLAT' AND w.late_mkt = 'FLAT' THEN 'True Flat'
            WHEN w.early_mkt = 'UP'   AND w.mid_mkt = 'FLAT' AND w.late_mkt = 'FLAT' THEN 'Faded Up Flat'
            WHEN w.early_mkt = 'DWN'  AND w.mid_mkt = 'FLAT' AND w.late_mkt = 'FLAT' THEN 'Faded Down Flat'
            WHEN w.early_mkt = 'FLAT' AND w.mid_mkt = 'UP'   AND w.late_mkt = 'FLAT' THEN 'Mid Lift Flat'
            WHEN w.early_mkt = 'FLAT' AND w.mid_mkt = 'DWN'  AND w.late_mkt = 'FLAT' THEN 'Mid Dip Flat'
            WHEN w.late_mkt = 'FLAT' THEN 'Late Flat'
            ELSE 'Non-Flat Day'
        END AS flat_day_type
    FROM with_calendar w
),

behavior_labeled AS (
    SELECT
        f.*,
        CASE
            WHEN f.is_fed_day = 1 THEN 'Fed Day - '
            WHEN f.is_month_end = 1 THEN 'Month-End - '
            WHEN f.is_quarterly = 1 THEN 'Quarterly Expiry - '
            WHEN f.is_russell = 1 THEN 'Russell Rebalance - '
            WHEN f.is_msci = 1 THEN 'MSCI Rebalance - '
            WHEN f.is_non_quarterly_expiry = 1 THEN 'Mid-Cycle Expiry - '
            ELSE 'Non-Event - '
        END AS event_prefix,

        CASE
            WHEN f.late_mkt = 'UP'   AND f.late_imb_dir = 'BUY' THEN 'Late Buy Build'
            WHEN f.late_mkt = 'DWN'  AND f.late_imb_dir = 'SELL' THEN 'Late Sell Reversal'
            WHEN f.evol_mid_late = 'MKT_REVERSAL' THEN 'Late Market Reversal'
            WHEN f.evol_mid_late = 'INTENSIFIED' THEN 'Late Pressure Build'
            WHEN f.flat_day_type LIKE 'True Flat%' THEN 'True Flat Session'
            WHEN f.flat_day_type LIKE 'Faded Up%' THEN 'Faded Up Close'
            WHEN f.flat_day_type LIKE 'Faded Down%' THEN 'Faded Down Close'
            WHEN f.flat_day_type LIKE 'Mid Lift%' THEN 'Midday Rally Flat'
            WHEN f.flat_day_type LIKE 'Mid Dip%' THEN 'Midday Dip Flat'
            WHEN f.flat_day_type LIKE 'Late Flat%' THEN 'Late Flat'
            ELSE 'Mixed/Neutral'
        END AS behavior_label
    FROM flat_labeled f
),

final AS (
    SELECT
        b.*,
        CONCAT(b.event_prefix, b.behavior_label) AS meta_classification,
        CASE
            WHEN b.behavior_label LIKE '%Buy%' THEN 'Late Buy'
            WHEN b.behavior_label LIKE '%Sell%' THEN 'Late Sell'
            WHEN b.behavior_label LIKE '%Reversal%' THEN 'Reversal'
            WHEN b.behavior_label LIKE '%Flat%' THEN 'Flat'
            WHEN b.behavior_label LIKE '%Build%' THEN 'Build'
            WHEN b.behavior_label LIKE '%Rally%' THEN 'Rally'
            WHEN b.behavior_label LIKE '%Dip%' THEN 'Dip'
            ELSE 'Mixed'
        END AS meta_group,
        CONCAT(
            b.early_class, ' -> ',
            b.evol_early_mid, ' -> ',
            b.mid_class, ' -> ',
            b.evol_mid_late, ' -> ',
            b.late_class
        ) AS day_summary_class
    FROM behavior_labeled b
),

-- === VOLATILITY FLAG SUBQUERY ===
intraday_vol AS (
    SELECT
        t.business_date,
        CASE
            WHEN (
                ROUND((p0830.trade_price - t.prev_close) / t.prev_close * 100, 3) > 0.7 OR
                ROUND((p0900.trade_price - t.prev_close) / t.prev_close * 100, 3) > 0.7 OR
                ROUND((p0930.trade_price - t.prev_close) / t.prev_close * 100, 3) > 0.7 OR
                ROUND((p1000.trade_price - t.prev_close) / t.prev_close * 100, 3) > 0.7 OR
                ROUND((p1030.trade_price - t.prev_close) / t.prev_close * 100, 3) > 0.7 OR
                ROUND((p1100.trade_price - t.prev_close) / t.prev_close * 100, 3) > 0.7 OR
                ROUND((p1130.trade_price - t.prev_close) / t.prev_close * 100, 3) > 0.7 OR
                ROUND((p1200.trade_price - t.prev_close) / t.prev_close * 100, 3) > 0.7 OR
                ROUND((p1230.trade_price - t.prev_close) / t.prev_close * 100, 3) > 0.7 OR
                ROUND((p1300.trade_price - t.prev_close) / t.prev_close * 100, 3) > 0.7 OR
                ROUND((p1330.trade_price - t.prev_close) / t.prev_close * 100, 3) > 0.7 OR
                ROUND((p1400.trade_price - t.prev_close) / t.prev_close * 100, 3) > 0.7 OR
                ROUND((p1430.trade_price - t.prev_close) / t.prev_close * 100, 3) > 0.7 OR
                ROUND((p1500.trade_price - t.prev_close) / t.prev_close * 100, 3) > 0.7 OR
                ROUND((p1530.trade_price - t.prev_close) / t.prev_close * 100, 3) > 0.7 OR
                ROUND((p1600.trade_price - t.prev_close) / t.prev_close * 100, 3) > 0.7 OR
                ROUND((p0830.trade_price - t.prev_close) / t.prev_close * 100, 3) < -0.7 OR
                ROUND((p0900.trade_price - t.prev_close) / t.prev_close * 100, 3) < -0.7 OR
                ROUND((p0930.trade_price - t.prev_close) / t.prev_close * 100, 3) < -0.7 OR
                ROUND((p1000.trade_price - t.prev_close) / t.prev_close * 100, 3) < -0.7 OR
                ROUND((p1030.trade_price - t.prev_close) / t.prev_close * 100, 3) < -0.7 OR
                ROUND((p1100.trade_price - t.prev_close) / t.prev_close * 100, 3) < -0.7 OR
                ROUND((p1130.trade_price - t.prev_close) / t.prev_close * 100, 3) < -0.7 OR
                ROUND((p1200.trade_price - t.prev_close) / t.prev_close * 100, 3) < -0.7 OR
                ROUND((p1230.trade_price - t.prev_close) / t.prev_close * 100, 3) < -0.7 OR
                ROUND((p1300.trade_price - t.prev_close) / t.prev_close * 100, 3) < -0.7 OR
                ROUND((p1330.trade_price - t.prev_close) / t.prev_close * 100, 3) < -0.7 OR
                ROUND((p1400.trade_price - t.prev_close) / t.prev_close * 100, 3) < -0.7 OR
                ROUND((p1430.trade_price - t.prev_close) / t.prev_close * 100, 3) < -0.7 OR
                ROUND((p1500.trade_price - t.prev_close) / t.prev_close * 100, 3) < -0.7 OR
                ROUND((p1530.trade_price - t.prev_close) / t.prev_close * 100, 3) < -0.7 OR
                ROUND((p1600.trade_price - t.prev_close) / t.prev_close * 100, 3) < -0.7
            ) THEN 1 ELSE 0
        END AS was_outside_range
    FROM auctionResearch.t_report_twap_imbalance_analysis AS t
    LEFT JOIN t_trade_price_snaps p0830 ON t.business_date=p0830.business_date AND p0830.ticker='SPY' AND p0830.snap_time='08:30:00'
    LEFT JOIN t_trade_price_snaps p0900 ON t.business_date=p0900.business_date AND p0900.ticker='SPY' AND p0900.snap_time='09:00:00'
    LEFT JOIN t_trade_price_snaps p0930 ON t.business_date=p0930.business_date AND p0930.ticker='SPY' AND p0930.snap_time='09:30:00'
    LEFT JOIN t_trade_price_snaps p1000 ON t.business_date=p1000.business_date AND p1000.ticker='SPY' AND p1000.snap_time='10:00:00'
    LEFT JOIN t_trade_price_snaps p1030 ON t.business_date=p1030.business_date AND p1030.ticker='SPY' AND p1030.snap_time='10:30:00'
    LEFT JOIN t_trade_price_snaps p1100 ON t.business_date=p1100.business_date AND p1100.ticker='SPY' AND p1100.snap_time='11:00:00'
    LEFT JOIN t_trade_price_snaps p1130 ON t.business_date=p1130.business_date AND p1130.ticker='SPY' AND p1130.snap_time='11:30:00'
    LEFT JOIN t_trade_price_snaps p1200 ON t.business_date=p1200.business_date AND p1200.ticker='SPY' AND p1200.snap_time='12:00:00'
    LEFT JOIN t_trade_price_snaps p1230 ON t.business_date=p1230.business_date AND p1230.ticker='SPY' AND p1230.snap_time='12:30:00'
    LEFT JOIN t_trade_price_snaps p1300 ON t.business_date=p1300.business_date AND p1300.ticker='SPY' AND p1300.snap_time='13:00:00'
    LEFT JOIN t_trade_price_snaps p1330 ON t.business_date=p1330.business_date AND p1330.ticker='SPY' AND p1330.snap_time='13:30:00'
    LEFT JOIN t_trade_price_snaps p1400 ON t.business_date=p1400.business_date AND p1400.ticker='SPY' AND p1400.snap_time='14:00:00'
    LEFT JOIN t_trade_price_snaps p1430 ON t.business_date=p1430.business_date AND p1430.ticker='SPY' AND p1430.snap_time='14:30:00'
    LEFT JOIN t_trade_price_snaps p1500 ON t.business_date=p1500.business_date AND p1500.ticker='SPY' AND p1500.snap_time='15:00:00'
    LEFT JOIN t_trade_price_snaps p1530 ON t.business_date=p1530.business_date AND p1530.ticker='SPY' AND p1530.snap_time='15:30:00'
    LEFT JOIN t_trade_price_snaps p1600 ON t.business_date=p1600.business_date AND p1600.ticker='SPY' AND p1600.snap_time='16:00:00'
    WHERE t.ticker='SPY'
)

SELECT
    f.*,
    v.was_outside_range,
    CASE WHEN v.was_outside_range = 1 THEN 'Intraday volatile' ELSE 'Intraday calm' END AS intraday_vol_label
FROM final f
LEFT JOIN intraday_vol v USING (business_date)
ORDER BY f.business_date DESC;

    """
    
    conn = get_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute(query)
    rows = cur.fetchall()
    
    # Clean up datetime/decimal/timedelta serialization
    for row in rows:
        for key, value in row.items():
            if isinstance(value, datetime.datetime):
                row[key] = value.strftime("%Y-%m-%d")
            elif isinstance(value, datetime.date):
                row[key] = value.strftime("%Y-%m-%d")
            elif isinstance(value, timedelta):
                # Convert timedelta to hours:minutes:seconds string if needed
                total_seconds = int(value.total_seconds())
                hours = total_seconds // 3600
                minutes = (total_seconds % 3600) // 60
                seconds = total_seconds % 60
                row[key] = f"{hours:02d}:{minutes:02d}:{seconds:02d}"
            elif isinstance(value, Decimal):
                row[key] = float(value)
            elif value is None:
                row[key] = None  # Keep nulls as null
    
    cur.close()
    conn.close()
    
    return jsonify(rows)


if __name__ == "__main__":
    import os
    port = int(os.environ.get("PORT", 8200))
    app.run(debug=False, host="0.0.0.0", port=port)
