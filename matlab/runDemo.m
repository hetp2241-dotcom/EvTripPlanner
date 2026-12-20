function runDemo(opts)
%RUNDEMO  End-to-end MATLAB demo of the BEV trip-planning workflow.
%
%   runDemo                       % core trip (Pune -> Mumbai) + modes
%   runDemo(refresh=true)         % re-download route data
%   runDemo(soc0=0.60)            % start at 60 % SOC
%   runDemo(long=true)            % also run the Pune -> Goa charging demo
%
%   Stages
%     1. fetchRouteData      real-time map data (OSRM + DEM + OSM limits)
%     2. buildDrivingCycle   route -> time-speed driving cycle
%     3. simulateBEV         SOC / energy / cost for Eco, Normal, Sport
%     4. visualizeResults    figures (route, cycle, SOC, energy, power)
%     5. exportSimulinkCycle .mat for Simulink's Driving Cycle Source
%     6. (optional) optimizeCharging on the long Pune -> Goa route
%
%   Requires only base MATLAB; Mapping Toolbox and Powertrain Blockset
%   unlock optional extras (basemaps/KML, Simulink models).

arguments
    opts.refresh (1,1) logical = false
    opts.soc0 (1,1) double = 0.95
    opts.long (1,1) logical = false
    opts.congestion (1,:) char = 'offpeak'
end

here = fileparts(mfilename('fullpath'));
outDir = fullfile(here, '..', 'results', 'matlab');
figDir = fullfile(here, '..', 'results', 'matlab', 'figures');
if ~isfolder(outDir); mkdir(outDir); end
if ~isfolder(figDir); mkdir(figDir); end

veh = bevParameters();
fprintf('\n=== Vehicle: %s (%.0f kWh usable, %.0f kW PMSM) ===\n', ...
        veh.name, veh.usable_kwh, veh.motor_peak_kw);

% ---- 1-3: core trip + driving modes --------------------------------------
fprintf('\n=== CORE TRIP: Pune -> Mumbai ===\n');
[route, meta] = fetchRouteData('Pune, Maharashtra, India', ...
    'Mumbai, Maharashtra, India', 'pune_mumbai', ...
    'cacheDir', fullfile(here, 'data'), 'refresh', opts.refresh);
fprintf('Route: %.1f km, OSRM free-flow %.0f min, limit coverage %.0f %%\n', ...
    meta.distance_km, meta.osrm_freeflow_min, 100*meta.limit_coverage);

fprintf('\nDriving-mode comparison (start SOC %.0f %%):\n', 100*opts.soc0);
[modeSims, tbl] = compareDrivingModes(route, veh, opts.soc0, opts.congestion);
writetable(tbl, fullfile(outDir, 'mode_comparison.csv'));

% ---- 4-5: figures + Simulink export ---------------------------------------
visualizeResults(route, meta, modeSims.Normal.cyc, modeSims.Normal.sim, ...
                 modeSims, figDir);
exportSimulinkCycle(modeSims.Normal.cyc, route, meta, ...
    fullfile(outDir, 'drivingCycle_pune_mumbai.mat'));

% ---- 6 (optional): long-route charging optimization ----------------------
if opts.long
    fprintf('\n=== LONG TRIP: Pune -> Goa (charging optimization) ===\n');
    [routeL, metaL] = fetchRouteData('Pune, Maharashtra, India', ...
        'Goa, India', 'pune_goa', 'cacheDir', fullfile(here, 'data'), ...
        'refresh', opts.refresh, 'elevationStep_m', 450);
    cycL = buildDrivingCycle(routeL, veh, 'Normal', opts.congestion);
    simL = simulateBEV(cycL, veh, 'Normal', opts.soc0);
    fprintf('Long trip: %.0f km, %.2f h, %.0f Wh/km\n', ...
        metaL.distance_km, simL.metrics.duration_h, ...
        simL.metrics.consumption_wh_per_km);

    stFile = fullfile(here, '..', 'python', 'data', ...
                      'charging_stations_corridor.csv');
    if isfile(stFile)
        st = readtable(stFile, 'TextType', 'char');
        st = geocodeStationTable(st);
        placed = placeStationsOnRoute(routeL, st, 20);
        fprintf('Stations on corridor: %d\n', height(placed));
        [plan, base] = optimizeCharging(routeL, simL, placed, veh, ...
                                        opts.soc0, 'balanced');
        fprintf('Baseline : feasible=%d, stops=%d\n', base.feasible, ...
                numel(base.stops));
        if plan.feasible
            fprintf('Optimized: %d stops, %.0f min charging, Rs %.0f, ' ...
                    'total %.1f h\n', numel(plan.stops), plan.charge_min, ...
                    plan.cost_inr, plan.total_min/60);
            for k = 1:numel(plan.stops)
                sp = plan.stops(k);
                fprintf('   %2d. %-34s km %5.1f  %2.0f %% -> %2.0f %%  ' ...
                       '%3.0f min  Rs %4.0f\n', k, sp.name, sp.s_km, ...
                       sp.arrive_soc*100, sp.depart_soc*100, sp.minutes, ...
                       sp.cost_inr);
            end
        end
    else
        fprintf('Station file not found; skip charging demo.\n');
    end
end

fprintf('\nDone. Figures: %s\nResults: %s\n', figDir, outDir);
end

function st = geocodeStationTable(st)
%GEOCODESTATIONTABLE  Resolve town_query column via Nominatim when needed.
if ismember('lat', st.Properties.VariableNames) && ...
   ~any(ismissing(st.lat))
    return;
end
if ~ismember('town_query', st.Properties.VariableNames)
    error('Station table needs lat/lon or town_query columns');
end
n = height(st);
st.lat = nan(n,1); st.lon = nan(n,1);
for k = 1:n
    try
        url = 'https://nominatim.openstreetmap.org/search';
        opt = weboptions('UserAgent', 'ev-trip-planner (educational)', ...
                         'Timeout', 20);
        h = webread(url, 'q', st.town_query{k}, 'format', 'json', ...
                   'limit', 1, opt);
        st.lat(k) = str2double(h(1).lat);
        st.lon(k) = str2double(h(1).lon);
    catch
        fprintf('  geocode failed for %s\n', st.town_query{k});
    end
    pause(1.0);
end
st = st(~isnan(st.lat), :);
end
