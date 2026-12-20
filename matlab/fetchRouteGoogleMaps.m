function [route, meta] = fetchRouteGoogleMaps(apiKey, origin, destination, departureTime)
%FETCHROUTEGOOGLEMAPS  Route data from the Google Maps Platform.
%
%   [route, meta] = fetchRouteGoogleMaps('YOUR_KEY', 'Pune, India', 'Mumbai, India')
%
%   Uses the Directions API (traffic-aware when departureTime is given) and
%   the Elevation API, producing the SAME output format as fetchRouteData so
%   the rest of the pipeline (cycle builder, simulator, chargers) runs
%   unchanged.  Enable "Directions API" and "Elevation API" on your Google
%   Cloud project.  Data (c) Google; per Google ToS, attribute Google when
%   you redistribute maps built with it.
%
%   Note: Google's ToS require displaying Google map tiles with the data;
%   this function extracts routing features only.  Use visualizeResults.m
%   (which plots on plain axes / Mapping Toolbox axes) or add Google's
%   attribution when embedding.

if nargin < 4; departureTime = []; end

% ---- Directions API ------------------------------------------------------
opt = weboptions('KeyName', 'key', 'KeyValue', apiKey, 'Timeout', 30);
params = {'origin', origin, 'destination', destination, 'mode', 'driving', ...
          'alternatives', 'false'};
if ~isempty(departureTime)
    params = [params, {'departure_time', num2str(departureTime), ...
                       'traffic_model', 'best_guess'}]; %#ok<AGROW>
end
dirs = webread('https://maps.googleapis.com/maps/api/directions/json', ...
              params{:}, opt);
if ~strcmp(dirs.status, 'OK')
    error('Google Directions error: %s', dirs.status);
end
leg = dirs.routes(1).legs(1);

% ---- geometry from each step's polyline -----------------------------------
lat = []; lon = [];
for k = 1:numel(leg.steps)
    c = decodePolyline(leg.steps(k).polyline.points);
    lat = [lat; c(:,1)]; %#ok<AGROW>
    lon = [lon; c(:,2)]; %#ok<AGROW>
end
sRaw = [0; cumsum(hypot(diff(lat)*111320, diff(lon)*111320.*cosd(lat(1:end-1))))];

% ---- Elevation API ---------------------------------------------------------
elev = nan(numel(lat),1);
for i = 1:500:numel(lat)                        % 500 locations per request
    rng = i : min(i+499, numel(lat));
    locs = cellstr(compose('%.6f,%.6f', lat(rng), lon(rng)));
    r = webread('https://maps.googleapis.com/maps/api/elevation/json', ...
                'locations', strjoin(locs, '|'), opt);
    if ~strcmp(r.status, 'OK')
        error('Google Elevation error: %s', r.status);
    end
    elev(rng) = cellfun(@(e) e.elevation, r.results);
end

% ---- uniform grid + grade ----------------------------------------------------
ds = 10;
s = (0:ds:(sRaw(end)-ds))';
route.lat = interp1(sRaw, lat, s);
route.lon = interp1(sRaw, lon, s);
route.ele_m = interp1(sRaw, elev, s);
win = max(3, 2*floor(250/ds/2)+1);
eleSm = movmean(route.ele_m, win);
route.grade_rad = atan(min(max(diff(eleSm)/ds, -0.12), 0.12));
route.grade_rad(end+1) = route.grade_rad(end);

% ---- implied speed limits from traffic-aware step durations ------------------
stepDist = cellfun(@(x) x.distance.value, num2cell(leg.steps));
stepDur = cellfun(@(x) x.duration.value, num2cell(leg.steps));
if isfield(leg.steps(1), 'duration_in_traffic')
    stepDur = cellfun(@(x) x.duration_in_traffic.value, num2cell(leg.steps));
end
stepCum = [0; cumsum(stepDist)] / max(sum(stepDist),1) * sRaw(end);
vStep = min(stepDist ./ max(stepDur,1) * 3.6, 120);
route.speed_limit_kmh = interp1(stepCum, vStep, s, 'linear', 'extrap');
route.highway_class = repmat({'google_traffic'}, numel(s), 1);
route.limit_source = repmat("google_duration", numel(s), 1);
route.s_m = s;

meta = struct('name', 'google', 'origin', origin, 'destination', destination, ...
    'distance_km', leg.distance.value/1000, ...
    'osrm_freeflow_min', leg.duration.value/60, ...
    'elevation_source', 'Google Maps Elevation API', ...
    'routing_source', 'Google Maps Directions API', ...
    'limit_coverage', 1, 'fetched', string(datetime('now')));
end

function c = decodePolyline(s)
%DECODEPOLYLINE  Standard encoded-polyline decoder (precision 1e-5).
c = zeros(0, 2); i = 1; la = 0; lo = 0;
while i <= numel(s)
    [dla, i] = varint_(s, i);
    [dlo, i] = varint_(s, i);
    la = la + dla; lo = lo + dlo;
    c(end+1,:) = [la*1e-5, lo*1e-5]; %#ok<AGROW>
end
end

function [v, i] = varint_(s, i)
res = 0; shift = 0;
while true
    b = double(s(i)) - 63; i = i + 1;
    res = bitor(res, bitshift(bitand(b, 31), shift));
    shift = shift + 5;
    if b < 32; break; end
end
if bitand(res, 1) == 1
    v = -(res + 1) / 2;
else
    v = res / 2;
end
end
