BEGIN;

-- The list card displays integer supply/exclusive areas. Keep the source
-- observation intact and flag differences too large for rounding or truncation.
CREATE OR REPLACE VIEW v2.listing_observation_area_quality AS
SELECT o.*,
       CASE WHEN o.area_status = 'VERIFIED' AND
                 abs(o.exclusive_area_m2 - substring(btrim(o.raw_area) FROM
                     '^[0-9]{1,6}[[:space:]]*/[[:space:]]*([0-9]{1,6})[[:space:]]*㎡$')::numeric) >= 1
            THEN 'CARD_AREA_CONFLICT'
            ELSE o.area_status
       END AS effective_area_status
FROM v2.listing_observation o;

COMMIT;
