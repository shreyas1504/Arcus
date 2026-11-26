-- E6: the calendar is SPY's bars; a Saturday or Sunday row would be a fabricated bar.
select cal_date from {{ ref('int_spy_calendar') }}
where extract(isodow from cal_date) in (6, 7)
