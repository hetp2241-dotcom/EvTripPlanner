function cyc = buildDrivingCycle(route, veh, mode, congestion, dt)
%BUILDDRIVINGCYCLE  Construct a time-speed driving cycle from map data.
%
%   cyc = buildDrivingCycle(route, veh, 'Normal', 'offpeak', 0.5)
%
%   The cycle follows the target speed profile
%       v_target = min( limit x congestion multiplier ,
%                      mode cruise cap ,
%                      curvature-based corner speed )
%   with a backward pass for feasible deceleration before every speed drop
%   and a forward pass for mode + powertrain-limited acceleration.  Urban
%   signal dwell events are injected from the congestion scenario.
%
%   route : struct from fetchRouteData (s_m, lat, lon, grade_rad,
%            speed_limit_kmh, highway_class)
%   veh   : struct from bevParameters
%   mode  : 'Eco' | 'Normal' | 'Sport'   (drivingModes)
%   cyc   : struct with t_s, v_ms, v_kmh, s_m, grade_rad, limit_kmh, stopped

if nargin < 4 || isempty(congestion); congestion = 'offpeak'; end
if nargin < 5 || isempty(dt); dt = 0.5; end

modes = drivingModes();
m = modes.(mode);
scen = congestionScenarios();
scen = scen.(congestion);

s = route.s_m(:);
ds = s(2) - s(1);
limit_ms = route.speed_limit_kmh(:) / 3.6;
cls = smoothClasses(route.highway_class(:), ds);

n = numel(s);

% --- target speed profile ----------------------------------------------
mult = ones(n,1);
for k = 1:n
    mult(k) = scenarioMult(scen, cls{k});
end
cap_ms = m.cruise_cap_kmh / 3.6;
% median-filter the limit (400 m) to suppress parallel-way matching flicker;
% floor major classes at 60 km/h (ramp/slipway tags on the main carriageway)
limWin = max(3, 2*floor(400/ds/2) + 1);
limit_ms = movmedian(limit_ms, limWin);
major = ismember(cls, {'motorway','trunk'});
limit_ms(major & limit_ms < 60/3.6) = 80/3.6;
vTarget = min(limit_ms .* mult, cap_ms);
vCorner = cornerSpeeds(route);
vTarget = min(vTarget, vCorner);
vTarget = max(vTarget, 0);

% --- urban stop events --------------------------------------------------
stops = stopEvents(s, cls, scen);
stopCells = zeros(size(stops.s_m));
for k = 1:numel(stops.s_m)
    stopCells(k) = find(s >= stops.s_m(k), 1);
end
stopCells = min(max(stopCells(stopCells > 0), 1), n);
vTarget(stopCells) = 0;

% --- backward pass: deceleration feasibility ----------------------------
vLim = vTarget;
for i = n-1:-1:1
    vLim(i) = min(vLim(i), sqrt(vLim(i+1)^2 + 2*m.decel_max_ms2*ds));
end

% --- forward pass: mode + power-limited acceleration --------------------
v = zeros(n,1);
for i = 2:n
    aPow = powerAccel(veh, v(i-1));
    a = min(m.accel_max_ms2, aPow);
    v(i) = min(vLim(i), sqrt(max(v(i-1),0)^2 + 2*a*ds));
    if v(i) < 1e-3 && vLim(i) < 1e-3; v(i) = 0; end
end

% --- distance -> time conversion with dwell periods ---------------------
dwellAt = zeros(n,1);
dwellAt(stopCells) = scen.stop_dwell_s;

tRows = []; vRows = []; sRows = []; gRows = []; lRows = [];
t = 0;
for i = 1:n
    tRows(end+1,1) = t;      %#ok<AGROW>
    vRows(end+1,1) = v(i);   %#ok<AGROW>
    sRows(end+1,1) = s(i);   %#ok<AGROW>
    gRows(end+1,1) = route.grade_rad(i);   %#ok<AGROW>
    lRows(end+1,1) = route.speed_limit_kmh(i); %#ok<AGROW>
    if v(i) <= 1e-6 && dwellAt(i) > 0
        t = t + dwellAt(i);
        tRows(end+1,1) = t;  vRows(end+1,1) = 0;   %#ok<AGROW>
        sRows(end+1,1) = s(i); gRows(end+1,1) = route.grade_rad(i); %#ok<AGROW>
        lRows(end+1,1) = route.speed_limit_kmh(i); %#ok<AGROW>
    end
    if i < n
        vMid = 0.5*(v(i) + v(i+1));
        t = t + ds / max(vMid, 0.5);
    end
end

% --- resample onto the uniform dt grid ----------------------------------
tq = (0:dt:tRows(end))';
cyc.t_s = tq;
cyc.v_ms = interp1(tRows, vRows, tq, 'linear', 0);
cyc.s_m = interp1(tRows, sRows, tq, 'linear', 0);
cyc.v_kmh = cyc.v_ms * 3.6;
cyc.grade_rad = interp1(s, route.grade_rad, cyc.s_m, 'linear', 0);
cyc.limit_kmh = interp1(s, route.speed_limit_kmh, cyc.s_m, 'linear', 0);
ci = max(1, min(n, round(interp1(s, 1:n, cyc.s_m, 'linear', 'extrap'))));
cyc.highway_class = cls(ci);
cyc.stopped = cyc.v_ms < 0.1;
end

% =========================================================================
function v = cornerSpeeds(route, aLat)
%CORNERSPEEDS  Curvature-limited speed [m/s], conservative 60 m look-ahead.
if nargin < 2; aLat = 2.6; end
lat = route.lat(:); lon = route.lon(:);
ds = route.s_m(2) - route.s_m(1);
dx = diff(lon) * 111320 .* cosd(lat(1:end-1));
dy = diff(lat) * 111320;
hdg = unwrap(atan2(dx, dy));
dth = abs([0; diff(hdg)] ./ ds);
kappa = movfun(@max, dth, [5 0]);            % 60 m look-ahead, conservative
kappa = [kappa; kappa(end)];
v = sqrt(aLat ./ max(kappa, 1e-9));
v = min(max(v, 0), 45);
end

function a = powerAccel(veh, v)
%POWERACCEL  Sustained acceleration at speed v (92 % of peak power).
if v > 1
    a = min(veh.motor_peak_kw * 1000 * 0.92 / (veh.test_mass_kg * v), 3.5);
else
    a = 3.5;
end
end

function clsSm = smoothClasses(cls, ds)
%SMOOTHCLASSES  Majority-vote class over a 300 m window.
win = max(3, 2*floor(300/ds/2) + 1);
uni = unique(cls);
best = cls;
bestCount = -ones(size(cls));
for k = 1:numel(uni)
    cnt = movmean(double(strcmp(cls, uni{k})), win);
    upd = cnt > bestCount;
    bestCount(upd) = cnt(upd);
    best(upd) = uni(k);
end
clsSm = best;
end

function stops = stopEvents(s, cls, scen)
%STOPEVENTS  Signal dwell events on urban road classes.
fields = fieldnames(scen.stop_spacing);
rows = [];
for f = 1:numel(fields)
    roadClass = fields{f};
    spacing = scen.stop_spacing.(roadClass);
    idx = find(strcmp(cls, roadClass));
    if isempty(idx); continue; end
    % contiguous runs of this class
    splits = mat2cell(idx, 1, diff([0; find(diff(idx) > 1); numel(idx)]));
    for r = 1:numel(splits)
        run = splits{r};
        if (run(end) - run(1)) * (s(2)-s(1)) < 300; continue; end
        s0 = s(run(1)); s1 = s(run(end));
        pos = (s0 : spacing : s1)';
        rows = [rows; pos]; %#ok<AGROW>
    end
end
rows = sort(rows);
% de-duplicate events closer than 500 m
keep = [];
for k = 1:numel(rows)
    if isempty(keep) || rows(k) - keep(end) >= 500
        keep(end+1,1) = rows(k); %#ok<AGROW>
    end
end
stops.s_m = keep;
end
