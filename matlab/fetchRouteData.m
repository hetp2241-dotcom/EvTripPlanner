function [route, meta] = fetchRouteData(origin, destination, name, opts)
%FETCHROUTEDATA  Acquire real-time open map data for a BEV trip.
%
%   [route, meta] = fetchRouteData('Pune, Maharashtra, India', ...
%                                  'Mumbai, Maharashtra, India', ...
%                                  'pune_mumbai')
%
%   Pipeline (mirrors the Python pipeline in ../python):
%     1. Nominatim geocoding of origin/destination
%     2. OSRM routing (OpenStreetMap), polyline6 geometry
%     3. Elevation from Open-Meteo (Copernicus DEM GLO-90)
%     4. OSM corridor tags via Overpass (real maxspeed + highway class)
%        - falls back to OSRM step-based class inference
%     5. Uniform 10 m distance grid + smoothed road grade
%
%   Outputs are cached to <cacheDir>/<name>_route.mat so repeat runs are
%   offline-reproducible.
%
%   Name/value options (all optional):
%     cacheDir          (default: same folder as this function + /data)
%     gridStep_m        (default: 10)
%     elevationStep_m   (default: 200)
%     refresh           (default: false)  re-download even if cached

arguments
    origin (1,:) char
    destination (1,:) char
    name (1,:) char
    opts.cacheDir (1,:) char = fullfile(fileparts(mfilename('fullpath')), 'data')
    opts.gridStep_m (1,1) double = 10
    opts.elevationStep_m (1,1) double = 200
    opts.refresh (1,1) logical = false
end

cacheFile = fullfile(opts.cacheDir, [name '_route.mat']);
if ~opts.refresh && isfile(cacheFile)
    S = load(cacheFile);
    route = S.route; meta = S.meta;
    fprintf('[fetchRouteData] loaded cache: %s (%.1f km)\n', ...
            name, meta.distance_km);
    return;
end
if ~isfolder(opts.cacheDir); mkdir(opts.cacheDir); end

fprintf('[fetchRouteData] %s -> %s\n', origin, destination);
[oLat, oLon] = geocodeOSM(origin);
[dLat, dLon] = geocodeOSM(destination);
osrm = osrmRoute(oLat, oLon, dLat, dLon);

r = osrm.routes(1);                     % webread parses JSON objects as structs
coords = decodePolyline(r.geometry);    % [lat lon]
nRaw = size(coords, 1);

% cumulative distance along the polyline
dLatDeg = diff(coords(:,1)) * 111320;
dLonDeg = diff(coords(:,2)) * 111320 .* cosd(coords(1:end-1,1));
sRaw = [0; cumsum(hypot(dLatDeg, dLonDeg))];

% ---- elevation (Open-Meteo, Copernicus DEM) --------------------------
idx = [1];
nextS = opts.elevationStep_m;
for i = 2:nRaw
    if sRaw(i) >= nextS
        idx(end+1) = i; %#ok<AGROW>
        nextS = nextS + opts.elevationStep_m;
    end
end
if idx(end) ~= nRaw; idx(end+1) = nRaw; end %#ok<AGROW>
eleSub = openMeteoElevation(coords(idx,1), coords(idx,2));
eleRaw = interp1(sRaw(idx), eleSub, sRaw);

% ---- road class + speed limits ----------------------------------------
fallbackCls = stepClassFallback(osrm, sRaw);
matchedCls = fallbackCls;
vmax = nan(nRaw,1);
try
    ways = overpassCorridorWays(coords);
    [matchedCls, vmax] = matchRouteToWays(coords, ways, fallbackCls);
    fprintf('[fetchRouteData] Overpass match: %d ways\n', max(ways.wayId));
catch ME
    fprintf('[fetchRouteData] Overpass unavailable (%s); ' ...
            'using step classes + statutory defaults\n', ME.message);
end

% ---- uniform distance grid --------------------------------------------
s = (0:opts.gridStep_m:(sRaw(end)-opts.gridStep_m))';
lat = interp1(sRaw, coords(:,1), s);
lon = interp1(sRaw, coords(:,2), s);
ele = interp1(sRaw, eleRaw, s);

ci = max(1, min(nRaw, floor(s ./ opts.gridStep_m) + 1));  % nearest raw idx
% (raw grid is irregular; use interp-style searchsorted)
ci = interp1(sRaw, 1:nRaw, s, 'nearest', 'linear');
ci = round(ci);
cls = matchedCls(ci);
vmaxG = vmax(ci);

lim = speedLimitDefaults();
L = zeros(size(s));
for k = 1:numel(s)
    L(k) = speedLimitFor(lim, cls{k});
end
fromOsm = ~isnan(vmaxG);
L(fromOsm) = vmaxG(fromOsm);
limitSource = repmat("class_default", numel(s), 1);
limitSource(fromOsm) = "osm_maxspeed";

% ---- road grade from smoothed elevation -------------------------------
win = max(3, 2*floor(250/opts.gridStep_m/2) + 1);     % ~250 m window
eleSm = movmean(ele, win);
grade = atan(min(max(diff(eleSm) ./ opts.gridStep_m, -0.12), 0.12));
grade = [grade; grade(end)];

route = struct('s_m', s, 'lat', lat, 'lon', lon, 'ele_m', ele, ...
               'grade_rad', grade, 'highway_class', cls, ...
               'speed_limit_kmh', L, 'limit_source', limitSource);

meta = struct('name', name, 'origin', origin, 'destination', destination, ...
    'distance_km', r.distance/1000, ...
    'osrm_freeflow_min', r.duration/60, ...
    'elevation_source', 'Open-Meteo / Copernicus DEM GLO-90', ...
    'routing_source', 'OSRM (OpenStreetMap)', ...
    'limit_coverage', mean(fromOsm), 'fetched', string(datetime('now')));

save(cacheFile, 'route', 'meta', '-v7.3');
fprintf('[fetchRouteData] %d samples, %.1f km, maxspeed coverage %.0f%%\n', ...
        numel(s), meta.distance_km, 100*meta.limit_coverage);
end

% =========================================================================
% Helpers (local to this file)
% =========================================================================
function [lat, lon] = geocodeOSM(place)
%GEOCODEOSM  Nominatim geocoding with a compliant User-Agent.
url = 'https://nominatim.openstreetmap.org/search';
opt = weboptions('UserAgent', 'ev-trip-planner (educational BEV simulation)', ...
                 'Timeout', 20);
hits = webread(url, 'q', place, 'format', 'json', 'limit', 1, opt);
if isempty(hits)
    error('Geocoder could not resolve: %s', place);
end
lat = str2double(hits(1).lat);
lon = str2double(hits(1).lon);
pause(1.0);                                  % Nominatim usage policy
end

function res = osrmRoute(oLat, oLon, dLat, dLon)
%OSRMROUTE  Driving route from the OSRM public demo server.
url = sprintf(['https://router.project-osrm.org/route/v1/driving/' ...
               '%.6f,%.6f;%.6f,%.6f'], oLon, oLat, dLon, dLat);
opt = weboptions('UserAgent', 'ev-trip-planner (educational)', 'Timeout', 30);
res = webread(url, 'overview', 'full', 'geometries', 'polyline6', ...
              'steps', 'true', 'annotations', 'false', opt);
if ~strcmp(res.code, 'Ok')
    error('OSRM error: %s', res.code);
end
end

function c = decodePolyline(s)
%DECODEPOLYLINE  Google/OSRM encoded polyline (precision 1e-6) -> [lat lon].
c = zeros(0, 2);
i = 1; la = 0; lo = 0;
while i <= numel(s)
    [dla, i] = varint_(s, i);
    [dlo, i] = varint_(s, i);
    la = la + dla; lo = lo + dlo;
    c(end+1, :) = [la*1e-6, lo*1e-6]; %#ok<AGROW>
end
end

function [v, i] = varint_(s, i)
%VARINT_  Decode one signed varint from an encoded polyline.
res = 0; shift = 0; b = 0;
while true
    b = double(s(i)) - 63; i = i + 1;
    res = bitor(res, bitshift(bitand(b, 31), shift));
    shift = shift + 5;
    if b < 32; break; end
end
if bitand(res, 1) == 1
    v = -(res + 1) / 2;        % two's-complement style zig-zag decoding
else
    v = res / 2;
end
end

function e = openMeteoElevation(lats, lons)
%OPENMETEOELEVATION  Batched elevation lookup (100 points per request).
e = zeros(numel(lats), 1);
for i = 1:100:numel(lats)
    rng = i : min(i+99, numel(lats));
    url = 'https://api.open-meteo.com/v1/elevation';
    la = strjoin(strsplit(sprintf('%.6f;', lats(rng)), ';'), ',');
    lo = strjoin(strsplit(sprintf('%.6f;', lons(rng)), ';'), ',');
    ok = false;
    for attempt = 1:4
        try
            opt = weboptions('UserAgent', 'ev-trip-planner', 'Timeout', 30);
            r = webread(url, 'latitude', la, 'longitude', lo, opt);
            e(rng) = r.elevation(:);
            ok = true; break;
        catch
            pause(5*attempt);
        end
    end
    if ~ok
        error('Open-Meteo elevation request failed after retries');
    end
    pause(1.0);
end
end

function ways = overpassCorridorWays(coords)
%OVERPASSCORRIDORWAYS  OSM ways near the route with highway/maxspeed tags.
mirrors = {'https://maps.mail.ru/osm/tools/overpass/api/interpreter', ...
           'https://overpass.kumi.systems/api/interpreter'};
s = [0; cumsum(hypot(diff(coords(:,1))*111320, ...
        diff(coords(:,2))*111320.*cosd(coords(1:end-1,1))))];
targets = 2000:2000:s(end);
idx = 1;
for t = targets(targets < s(end))
    idx(end+1) = find(s >= t, 1); %#ok<AGROW>
end
if idx(end) ~= size(coords,1); idx(end+1) = size(coords,1); end %#ok<AGROW>

latCell = {}; lonCell = {}; clsCell = {}; msCell = {}; idCell = {};
seen = containers.Map('KeyType', 'double', 'ValueType', 'logical');
batches = 1:12:numel(idx);
for b = 1:numel(batches)
    rng = idx(min(batches(b), end) : min(batches(b)+11, end));
    pairs = strjoin(arrayfun(@(i) sprintf('%.5f,%.5f', coords(i,1), ...
        coords(i,2)), rng, 'UniformOutput', false), ',');
    q = ['[out:json][timeout:60];way(around:400,' pairs ')' ...
         '["highway"]["highway"~"^(motorway|trunk|primary|secondary|' ...
         'tertiary|unclassified|residential|_link)$"];out tags geom;'];
    els = [];
    for m = 1:numel(mirrors)
        for attempt = 1:3
            try
                opt = weboptions('UserAgent', 'ev-trip-planner', ...
                    'Timeout', 90, 'RequestMethod', 'post');
                res = webread(mirrors{m}, 'data', q, opt);
                if isfield(res, 'elements')
                    els = res.elements;      % struct array (JSON array of objects)
                end
                break;
            catch
                pause(4*attempt);
            end
        end
        if ~isempty(els); break; end
    end
    for e = 1:numel(els)
        el = els(e);
        if isKey(seen, el.id); continue; end
        seen(el.id) = true;
        tag = el.tags;
        if ~isfield(tag, 'maxspeed'); ms = NaN; else; ms = parseMaxspeed(tag.maxspeed); end
        geom = el.geometry;
        for g = 1:numel(geom)
            latCell{end+1} = geom(g).lat;   %#ok<AGROW>
            lonCell{end+1} = geom(g).lon;   %#ok<AGROW>
            clsCell{end+1} = tag.highway;   %#ok<AGROW>
            msCell{end+1} = ms;             %#ok<AGROW>
            idCell{end+1} = el.id;          %#ok<AGROW>
        end
    end
    pause(2.0);
end
ways = struct('lat', [latCell{:}], 'lon', [lonCell{:}], ...
              'cls', clsCell, 'maxspeed', [msCell{:}], ...
              'wayId', [idCell{:}]);
end

function v = parseMaxspeed(tag)
%PARSEMAXSPEED  OSM maxspeed tag -> km/h (NaN when unusable).
tk = regexp(tag, '^\s*(\d+(?:\.\d+)?)\s*(mph)?', 'tokens', 'once');
if isempty(tk)
    v = NaN;
else
    v = str2double(tk{1});
    if numel(tk) > 1 && strcmp(tk{2}, 'mph'); v = v * 1.60934; end
end
end

function [cls, vmax] = matchRouteToWays(coords, ways, fallbackCls)
%MATCHROUTETOWAYS  Nearest-way-vertex match (route samples <-> way vertices).
if isempty(ways) || isempty(ways.lat)
    cls = fallbackCls; vmax = nan(size(coords,1),1); return;
end
n = size(coords, 1);
% equirectangular projection around route mean
lat0 = mean(coords(:,1));
wx = (ways.lon * pi/180) * 6371000 * cos(lat0*pi/180);
wy = (ways.lat * pi/180) * 6371000;
rx = (coords(:,2) * pi/180) * 6371000 * cos(lat0*pi/180);
ry = (coords(:,1) * pi/180) * 6371000;
idx = dsearchn([wx wy], [rx ry]);            % nearest way vertex
d = hypot(wx(idx)-rx, wy(idx)-ry);
ok = d <= 50;
cls = fallbackCls;
vmax = nan(n,1);
vmax(ok) = ways.maxspeed(idx(ok));
for k = find(ok(:))'
    cls{k} = ways.cls{idx(k)};
end
end

function cls = stepClassFallback(osrm, sRaw)
%STEPCLASSFALLBACK  Road class from OSRM step names/refs (heuristic).
steps = osrm.routes(1).legs(1).steps;
d = zeros(1, numel(steps));
for k = 1:numel(steps); d(k) = steps(k).distance; end
cum = [0, cumsum(d)] / max(sum(d), 1) * sRaw(end);
cls = cell(1, numel(steps));
for k = 1:numel(steps)
    if ~isfield(steps(k), 'name'); nm = ''; else; nm = lower(steps(k).name); end
    if ~isfield(steps(k), 'ref'); rf = ''; else; rf = upper(steps(k).ref); end
    toks = regexp(rf, '[; ]+', 'split');
    toks = toks(~cellfun(@isempty, toks));
    if ~isempty(regexpi(nm, 'expressway|freeway', 'once'))
        c = 'motorway';
    elseif any(cellfun(@(t) strncmp(t, 'NH', 2), toks))
        c = 'trunk';
    elseif any(cellfun(@(t) strncmp(t, 'SH', 2), toks))
        c = 'secondary';
    elseif ~isempty(nm)
        c = 'primary';
    else
        c = 'unclassified';
    end
    cls{k} = c;
end
ci = max(1, min(numel(steps), round(interp1(cum, 1:numel(steps), sRaw, ...
        'nearest', 'linear')));
clsOut = cls(ci);
clsOut = clsOut(:);
end
