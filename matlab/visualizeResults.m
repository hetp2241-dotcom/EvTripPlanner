function visualizeResults(route, meta, cyc, sim, modeSims, outDir)
%VISUALIZERESULTS  Route, cycle and simulation figures.
%
%   visualizeResults(route, meta, cyc, sim, modeSims, outDir)
%
%   route    : struct from fetchRouteData
%   meta     : route metadata
%   cyc      : Normal-mode driving cycle (struct from buildDrivingCycle)
%   sim      : Normal-mode simulation (simulateBEV output)
%   modeSims : struct of simulations per mode (Eco/Normal/Sport)
%   outDir   : output folder for PNG figures (created if missing)

if nargin < 6; outDir = fullfile(pwd, 'figures'); end
if ~isfolder(outDir); mkdir(outDir); end

mc = struct('Eco', [0 158 112]/255, 'Normal', [0 114 178]/255, ...
            'Sport', [213 94 0]/255);
km = route.s_m / 1000;

% ---- 01 route map ------------------------------------------------------
fig = figure('Name', 'Route', 'Position', [50 50 900 600], 'Visible', 'off');
hold on; box on; grid on;
if license('test', 'MAP_Toolbox')
    geoplot(route.lat, route.lon, 'Color', [0.55 0.65 0.75]);
    geoscatter(route.lat(1:10:end), route.lon(1:10:end), 4, ...
               route.ele_m(1:10:end), 'filled');
    colorbar; colormap(flipud(parula)); cb = colorbar;
    cb.Label.String = 'Elevation [m]';
else
    scatter(route.lon, route.lat, 4, route.ele_m, 'filled'); hold on;
    plot(route.lon, route.lat, '-', 'Color', [0.6 0.6 0.6]);
    xlabel('Longitude [deg E]'); ylabel('Latitude [deg N]');
    cb = colorbar; cb.Label.String = 'Elevation [m]';
end
plot(route.lon(1), route.lat(1), 'p', 'MarkerSize', 14, ...
     'MarkerFaceColor', mc.Normal, 'MarkerEdgeColor', 'k');
plot(route.lon(end), route.lat(end), 'p', 'MarkerSize', 14, ...
     'MarkerFaceColor', mc.Sport, 'MarkerEdgeColor', 'k');
title(sprintf('Simulated route: %s to %s (%.0f km)', ...
      meta.origin, meta.destination, meta.distance_km));
exportgraphics(fig, fullfile(outDir, 'fig01_route_map.png'), 'Resolution', 150);

% ---- 02 elevation profile ----------------------------------------------
fig = figure('Name', 'Elevation', 'Position', [50 50 900 400], 'Visible', 'off');
yyaxis left
area(km, route.ele_m, 'FaceColor', [0.33 0.7 0.91], 'FaceAlpha', 0.45);
ylabel('Elevation [m]'); hold on;
yyaxis right
plot(cyc.s_m/1000, cyc.v_kmh, '-', 'Color', mc.Sport);
ylabel('Speed [km/h]');
xlabel('Distance along route [km]'); grid on;
title('Elevation profile (Copernicus DEM) and simulated speed');
exportgraphics(fig, fullfile(outDir, 'fig02_elevation_profile.png'), ...
               'Resolution', 150);

% ---- 03 driving cycle ----------------------------------------------------
fig = figure('Name', 'Cycle', 'Position', [50 50 900 380], 'Visible', 'off');
plot(cyc.t_s/60, cyc.v_kmh, 'Color', mc.Normal);
hold on; plot(cyc.t_s/60, cyc.limit_kmh, '--', 'Color', [0.5 0.5 0.5]);
xlabel('Time [min]'); ylabel('Speed [km/h]'); grid on;
legend('Cycle speed', 'Speed limit (OSM)', 'Location', 'northeast');
title('Driving cycle constructed from real-time map data');
exportgraphics(fig, fullfile(outDir, 'fig03_driving_cycle.png'), ...
               'Resolution', 150);

% ---- 04 SOC by mode ------------------------------------------------------
fig = figure('Name', 'SOC', 'Position', [50 50 900 420], 'Visible', 'off');
hold on; grid on;
fn = fieldnames(modeSims);
leg = cell(1, numel(fn));
for k = 1:numel(fn)
    s = modeSims.(fn{k}).ts;
    plot(s.s_m/1000, s.soc_pct, 'LineWidth', 1.0, 'Color', mc.(fn{k}));
    leg{k} = sprintf('%s (end %.1f %%)', fn{k}, s.soc_pct(end));
end
yline(10, '--', '10 % reserve', 'Color', mc.Sport);
xlabel('Distance along route [km]'); ylabel('State of charge [%]');
legend(leg{:}, 'Location', 'southwest');
title('State of charge along the trip - driving-mode comparison');
exportgraphics(fig, fullfile(outDir, 'fig04_soc_modes.png'), 'Resolution', 150);

% ---- 05 energy breakdown -------------------------------------------------
fig = figure('Name', 'Energy', 'Position', [50 50 900 420], 'Visible', 'off');
comps = {'aero','rolling','grade_net','accel_kinetic','aux', ...
         'motor_loss','friction_brake'};
labels = {'Aerodynamic','Rolling','Grade (net)','Kinetic (accel)', ...
          'Auxiliaries','E-drive losses','Friction brakes'};
fn = fieldnames(modeSims);
Y = zeros(numel(fn), numel(comps));
for k = 1:numel(fn)
    for c = 1:numel(comps)
        Y(k, c) = modeSims.(fn{k}).metrics.energy_breakdown_kwh.(comps{c});
    end
end
hold on; grid on;
bar(Y, 0.55, 'stacked');
set(gca, 'XTickLabel', fn);
ylabel('Energy [kWh]');
title('Energy components per driving mode (battery-out; regen is a credit)');
legend(labels{:}, 'Location', 'eastoutside');
exportgraphics(fig, fullfile(outDir, 'fig05_energy_breakdown.png'), ...
               'Resolution', 150);

% ---- 06 power flow --------------------------------------------------------
fig = figure('Name', 'Power', 'Position', [50 50 900 380], 'Visible', 'off');
ts = sim.ts;
plot(ts.t_s/60, ts.p_batt_kw, 'Color', mc.Normal); hold on;
neg = ts.p_batt_kw < 0;
fill([ts.t_s(neg)/60; flip(ts.t_s(neg)/60)], ...
     [ts.p_batt_kw(neg); zeros(sum(neg),1)], ...
     mc.Eco, 'FaceAlpha', 0.4, 'EdgeColor', 'none');
yline(0, 'k-'); grid on;
xlabel('Time [min]'); ylabel('Electrical power [kW]');
title('Battery power over the trip (regeneration shaded green)');
exportgraphics(fig, fullfile(outDir, 'fig07_power_flow.png'), 'Resolution', 150);

fprintf('[visualizeResults] figures written to %s\n', outDir);
end
