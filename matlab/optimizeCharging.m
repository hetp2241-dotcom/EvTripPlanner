function [plan, base] = optimizeCharging(route, sim, stations, veh, soc0, objective)
%OPTIMIZECHARGING  Charging-stop planning for long trips (Advanced Ext. 2).
%
%   [plan, base] = optimizeCharging(route, sim, stations, veh, 0.95, 'balanced')
%
%   route    : struct from fetchRouteData (long route)
%   sim      : Normal-mode simulation of that route (provides energy/time
%              profiles E(s), T(s))
%   stations : table with columns  name, operator, lat, lon, max_kw,
%              price_inr_per_kwh   (projected onto the route first via
%              placeStationsOnRoute)
%   soc0     : start SOC fraction
%   objective: 'min_time' | 'min_cost' | 'balanced'
%              balanced minimises minutes + rupees / (value of time / 60)
%
%   plan     : optimized plan (stops, charge_min, cost_inr, total_min, ...)
%   base     : naive baseline (drive-to-reserve, charge to 80 %)
%
%   Method: dynamic programming over a discretised SOC grid.
%   Nodes: origin, each station, destination.  State: SOC on arrival.
%   Decisions at a station: charge target + next node (skipping allowed).
%   Charge time integrates the pack taper curve capped by station power.

if nargin < 6; objective = 'balanced'; end
votInrPerH = 400;

% ---- route energy & time profile ----------------------------------------
sEnd = sim.ts.s_m(end);
sNodes = [0; stations.s_km * 1000; sEnd];
ns = numel(sNodes);
E = zeros(ns);                                   % kWh between nodes
Tm = zeros(ns);                                  % minutes between nodes
sProf = sim.ts.s_m;
dtS = sim.ts.t_s(2) - sim.ts.t_s(1);
eProf = cumsum([0; sim.ts.p_batt_kw(1:end-1) * dtS / 3.6e6]);  % kWh vs s
tProf = sim.ts.t_s / 60;
eAt = @(s) interp1(sProf, eProf, s, 'linear', 'extrap');
tAt = @(s) interp1(sProf, tProf, s, 'linear', 'extrap');
for i = 1:ns
    for j = i+1:ns
        E(i,j) = eAt(sNodes(j)) - eAt(sNodes(i));
        Tm(i,j) = tAt(sNodes(j)) - tAt(sNodes(i));
    end
end

% ---- per-station charge tables -------------------------------------------
reserve = veh.soc_reserve;
socGrid = (reserve:0.005:0.95)';               % SOC grid
ng = numel(socGrid);
ovh = veh.charge_plug_overhead_min;
tTab = zeros(ns, ng); gTab = zeros(ns, ng);
for i = 2:ns-1
    [tTab(i,:), gTab(i,:)] = chargeTimeTable(veh, stations.max_kw(i-1), socGrid);
end

switch objective
    case 'min_time';  wT = 1.0;   wC = 1e-7;
    case 'min_cost';  wT = 1e-7;  wC = 1.0;
    otherwise;         wT = 1.0;  wC = 60.0 / votInrPerH;   % balanced
end

% ---- backward DP ----------------------------------------------------------
BIG = 1e12;
V = BIG * ones(ns, ng);
V(ns,:) = 0;                                    % destination node
choice = cell(ns, ng);
for i = ns-1:-1:1
    canCharge = (i > 1) && (i < ns);
    for j = i+1:ns
        arr = socGrid - E(i,j) / veh.usable_kwh;   % arrival at j per departure
        arrIdx = max(1, min(ng, round(interp1(socGrid, 1:ng, arr, ...
                   'linear', 'extrap'))));
        feas = arr >= reserve - 1e-9;
        vNext = BIG * ones(ng,1); vNext(feas) = V(j, arrIdx(feas));
        driveObj = wT * Tm(i,j);
        if ~canCharge
            cand = driveObj + vNext;
            better = cand < V(i,:);
            V(i, better) = cand(better);
            for a = find(better(:))'
                choice{i,a} = struct('j', j, 'tgIdx', a);
            end
            continue;
        end
        % charge matrices [arrival a (rows), target tg (cols)]
        dt = tTab(i,:) - tTab(i,:)';            % (a,tg) minutes
        dg = gTab(i,:) - gTab(i,:)';
        valid = triu(ones(ng), 1) > 0;          % tg > a
        price = stations.price_inr_per_kwh(i-1);
        chargeMin = dt + ovh; chargeMin(~valid) = 0;
        chargeObj = wT * chargeMin + wC * dg * price;
        chargeObj(~valid) = BIG;
        obj = chargeObj + driveObj + repmat(vNext', ng, 1);
        [bestVal, bestTg] = min(obj, [], 2);
        better = bestVal < V(i,:);
        V(i, better) = bestVal(better);
        for a = find(better(:))'
            choice{i,a} = struct('j', j, 'tgIdx', bestTg(a));
        end
    end
end

a0 = max(1, min(ng, find(socGrid >= soc0, 1)));
if isempty(a0); a0 = ng; end
if V(1, a0) >= BIG/2
    plan = struct('feasible', false, 'stops', {}, 'note', ...
                  'no feasible plan with the given stations');
else
    % ---- reconstruct -------------------------------------------------------
    stops = struct('name', {}, 'operator', {}, 's_km', {}, 'arrive_soc', ...
                   {}, 'depart_soc', {}, 'minutes', {}, 'grid_kwh', {}, ...
                   'cost_inr', {}, 'power_kw', {});
    i = 1; a = a0; guard = 0;
    while i < ns && guard < 40
        guard = guard + 1;
        ch = choice{i, a};
        if isempty(ch); break; end
        j = ch.j; tg = ch.tgIdx;
        if i > 1 && tg > a
            st = stations(i-1, :);
            minutes = (tTab(i,tg) - tTab(i,a)) + ovh;
            gkwh = gTab(i,tg) - gTab(i,a);
            stops(end+1) = struct('name', st.name, 'operator', ...
                st.operator, 's_km', st.s_km, 'arrive_soc', socGrid(a), ...
                'depart_soc', socGrid(tg), 'minutes', minutes, ...
                'grid_kwh', gkwh, 'cost_inr', gkwh * st.price_inr_per_kwh, ...
                'power_kw', st.max_kw); %#ok<AGROW>
        end
        arr = socGrid(tg) - E(i,j) / veh.usable_kwh;
        a = max(1, min(ng, find(socGrid >= arr - 1e-9, 1)));
        if isempty(a); a = ng; end
        i = j;
    end
    chargeMin = sum([stops.minutes]);
    cost = sum([stops.cost_inr]);
    socEnd = soc0 - (eAt(sEnd)) / veh.usable_kwh;
    if ~isempty(stops)
        socEnd = stops(end).depart_soc - (eAt(sEnd) - ...
                 eAt(stops(end).s_km*1000)) / veh.usable_kwh;
    end
    plan = struct('feasible', true, 'objective', objective, 'stops', stops, ...
        'charge_min', chargeMin, 'drive_min', tProf(end), ...
        'total_min', tProf(end) + chargeMin, 'cost_inr', cost, ...
        'soc_end', socEnd);
end

% ---- naive baseline -------------------------------------------------------
base = planBaseline(stations, sProf, eProf*1000, veh, soc0);
end

% =========================================================================
function [tAt, gAt] = chargeTimeTable(veh, powerCapKw, grid)
%CHARGETIMETABLE  Cumulative minutes & grid kWh from SOC=0.05 to each level.
fine = (0.05:0.0025:1.0)';
kw = interp1(veh.charge_soc, veh.charge_kw, fine, 'linear', 3);
kw = min(kw, powerCapKw);  kw = max(kw, 3.0);
dPack = diff(fine) * veh.usable_kwh;          % len = numel(fine) - 1
cumMin = [0; cumsum(dPack ./ kw(1:end-1) * 60)];
cumGrid = [0; cumsum(dPack)] / veh.charge_efficiency;
tAt = interp1(fine, cumMin, grid, 'linear', 0);
gAt = interp1(fine, cumGrid, grid, 'linear', 0);
end

function base = planBaseline(stations, sProf, eWh, veh, soc0)
%PLANBASELINE  Drive to the reserve, then fast-charge to 80 % (last chance).
reserve = veh.soc_reserve;
sEnd = sProf(end);
stops = {};
soc = soc0; sNow = 0; guard = 0;
eAt = @(s) interp1(sProf, eWh, s, 'linear', 'extrap');
while soc - (eAt(sEnd) - eAt(sNow)) / 1000 / veh.usable_kwh < reserve
    guard = guard + 1;
    if guard > 12 || isempty(stations)
        base = struct('feasible', false, 'stops', stops); return;
    end
    eRel = eAt(sProf) - eAt(sNow);              % energy from current position
    socProf = soc - eRel / 1000 / veh.usable_kwh;
    below = find(socProf < reserve, 1);
    if isempty(below); sStar = sEnd; else; sStar = sProf(below); end
    cands = find(stations.s_km*1000 > sNow + 1 & ...
                 stations.s_km*1000 <= sStar + 1000);
    if isempty(cands)
        base = struct('feasible', false, 'stops', stops); return;
    end
    st = stations(cands(end), :);
    socArr = soc - (eAt(st.s_km*1000) - eAt(sNow)) / 1000 / veh.usable_kwh;
    tt = chargeTimeTable(veh, st.max_kw, [socArr, 0.80]);
    minutes = max(tt(1,2) - tt(1,1), 0) + veh.charge_plug_overhead_min;
    gkwh = max(tt(2,2) - tt(2,1), 0);
    stops{end+1} = struct('name', st.name, 'operator', st.operator, ...
        's_km', st.s_km, 'arrive_soc', socArr, 'depart_soc', 0.80, ...
        'minutes', minutes, 'grid_kwh', gkwh, ...
        'cost_inr', gkwh * st.price_inr_per_kwh, 'power_kw', st.max_kw); %#ok<AGROW>
    soc = 0.80; sNow = st.s_km * 1000;
end
socEnd = soc - (eAt(sEnd) - eAt(sNow)) / 1000 / veh.usable_kwh;
base = struct('feasible', true, 'stops', stops, ...
    'charge_min', sum(cellfun(@(x) x.minutes, stops)), ...
    'cost_inr', sum(cellfun(@(x) x.cost_inr, stops)), ...
    'soc_end', socEnd, ...
    'note', 'drive-to-reserve, charge to 80 %');
end
