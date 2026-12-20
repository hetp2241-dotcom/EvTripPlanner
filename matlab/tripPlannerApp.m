function tripPlannerApp
%TRIPPLANNERAPP  Interactive BEV trip planner (programmatic uifigure app).
%
%   >> tripPlannerApp
%
%   An App-Designer-style interface without requiring the .mlapp format:
%     - origin / destination edit fields (Nominatim geocoded)
%     - driving-mode selector (Eco / Normal / Sport)  [Advanced Extension 1]
%     - congestion scenario, start SOC, home tariff
%     - Run button -> route, elevation, driving cycle, SOC trace, power,
%       and a metrics table (energy, Wh/km, cost, range)
%
%   All heavy lifting reuses the same functions as the scripts
%   (fetchRouteData, buildDrivingCycle, simulateBEV), so the app is a thin
%   user interface over the workflow.  To migrate to App Designer, copy
%   the components into a new .mlapp and attach runTrip as the Run button
%   callback.

veh = bevParameters();
state = struct('route', [], 'meta', [], 'cyc', [], 'sim', []);

% ---- figure scaffold ------------------------------------------------------
fig = uifigure('Name', 'BEV Trip Planner', 'Position', [80 60 1060 680]);
gl = uigridlayout(fig, [4 1]);
gl.RowHeight = [30 34 30 '1x'];
gl.ColumnWidth = '1x';

% ---- control row ----------------------------------------------------------
cg = uigridlayout(gl, [1 8]);
cg.RowHeight = '1x';
cg.ColumnWidth = [110 '1x' 110 '1x' 90 '1x' 90 110];

lblOrigin = uilabel(cg, 'Text', 'Origin:');
edOrigin = uieditfield(cg, 'Value', 'Pune, Maharashtra, India');
lblDest = uilabel(cg, 'Text', 'Destination:');
edDest = uieditfield(cg, 'Value', 'Mumbai, Maharashtra, India');

cg2 = uigridlayout(gl, [1 8]);
cg2.RowHeight = '1x';
cg2.ColumnWidth = [110 '1x' 130 '1x' 110 '1x' 120 100];
lblMode = uilabel(cg2, 'Text', 'Driving mode:');
ddMode = uidropdown(cg2, 'Items', {'Eco', 'Normal', 'Sport'}, ...
                    'Value', 'Normal');
lblCong = uilabel(cg2, 'Text', 'Traffic scenario:');
ddCong = uidropdown(cg2, 'Items', ...
    {'offpeak', 'evening_peak'}, 'Value', 'offpeak');
lblSoc = uilabel(cg2, 'Text', 'Start SOC %:');
slSoc = uislider(cg2, 'Min', 20, 'Max', 100, 'Value', 95);
btnRun = uibutton(cg2, 'Text', 'Run trip', 'ButtonPushedFcn', @onRun);

cg3 = uigridlayout(gl, [1 4]);
cg3.RowHeight = '1x';
cg3.ColumnWidth = [110 '1x' 110 '1x'];
lblTariff = uilabel(cg3, 'Text', 'Tariff INR/kWh:');
edTariff = uieditfield(cg3, 'numeric', 'Value', veh.home_tariff_inr_per_kwh, ...
    'Limits', [0 100], 'RoundFractionalDigits', 2);
lblStatus = uilabel(cg3, 'Text', 'Ready.', 'FontColor', [0.35 0.35 0.35]);

% ---- tabs -----------------------------------------------------------------
tg = uitabgroup(gl);
tab1 = uitab(tg, 'Title', 'Route & elevation');
tab2 = uitab(tg, 'Title', 'Cycle, SOC & power');
tab3 = uitab(tg, 'Title', 'Trip metrics');

axRoute = uiaxes(tab1); axRoute.Position = [12 60 510 500];
axElev = uiaxes(tab1); axElev.Position = [530 60 500 500];
axCyc = uiaxes(tab2); axCyc.Position = [12 330 1018 230];
axSoc = uiaxes(tab2); axSoc.Position = [12 60 500 230];
axPow = uiaxes(tab2); axPow.Position = [530 60 500 230];
tblMetrics = uitable(tab3);
tblMetrics.Position = [12 40 1018 540];

% ---- callbacks ------------------------------------------------------------
    function onRun(~, ~)
        try
            setBusy('Fetching route data...');
            tariff = edTariff.Value;
            veh.home_tariff_inr_per_kwh = tariff;
            origin = edOrigin.Value;
            destination = edDest.Value;
            [state.route, state.meta] = fetchRouteData(origin, destination, ...
                'app_route', 'cacheDir', fullfile(fileparts( ...
                mfilename('fullpath')), 'data'));

            setBusy('Building driving cycle...');
            mode = ddMode.Value;
            state.cyc = buildDrivingCycle(state.route, veh, mode, ddCong.Value);
            setBusy('Simulating BEV trip...');
            soc0 = slSoc.Value / 100;
            state.sim = simulateBEV(state.cyc, veh, mode, soc0);
            drawAll();
            setBusy(sprintf('Done: %.0f km, %.0f Wh/km, cost Rs %.0f.', ...
                state.sim.metrics.distance_km, ...
                state.sim.metrics.consumption_wh_per_km, ...
                state.sim.metrics.cost_inr));
        catch ME
            setBusy(['Error: ' ME.message]);
            rethrow(ME);
        end
    end

    function drawAll()
        r = state.route; c = state.cyc; s = state.sim;
        % --- route
        scatter(axRoute, r.lon, r.lat, 5, r.ele_m, 'filled');
        hold(axRoute, 'on');
        plot(axRoute, r.lon, r.lat, '-', 'Color', [0.6 0.6 0.6]);
        plot(axRoute, r.lon(1), r.lat(1), 'p', 'MarkerFaceColor', 'b', ...
             'MarkerSize', 12);
        plot(axRoute, r.lon(end), r.lat(end), 'p', 'MarkerFaceColor', 'r', ...
             'MarkerSize', 12);
        hold(axRoute, 'off');
        xlabel(axRoute, 'Longitude [deg E]'); ylabel(axRoute, 'Latitude [deg N]');
        title(axRoute, sprintf('Route: %s to %s (%.0f km)', ...
              state.meta.origin, state.meta.destination, ...
              state.meta.distance_km));
        cb = colorbar(axRoute); cb.Label.String = 'Elevation [m]';
        colormap(axRoute, parula);
        % --- elevation
        area(axElev, r.s_m/1000, r.ele_m, 'FaceColor', [0.33 0.7 0.91]);
        ylabel(axElev, 'Elevation [m]'); xlabel(axElev, 'Distance [km]');
        title(axElev, 'Elevation profile (Copernicus DEM)');
        % --- cycle
        plot(axCyc, c.t_s/60, c.v_kmh, 'LineWidth', 0.8); hold(axCyc, 'on');
        plot(axCyc, c.t_s/60, c.limit_kmh, '--', 'Color', [0.5 0.5 0.5]);
        hold(axCyc, 'off');
        xlabel(axCyc, 'Time [min]'); ylabel(axCyc, 'Speed [km/h]');
        title(axCyc, 'Driving cycle from real-time map data');
        % --- SOC
        plot(axSoc, s.ts.s_m/1000, s.ts.soc_pct, 'LineWidth', 1.2); hold(axSoc, 'on');
        yline(axSoc, 10, '--', '10 % reserve', 'LabelHorizontalAlignment', 'left');
        hold(axSoc, 'off');
        xlabel(axSoc, 'Distance [km]'); ylabel(axSoc, 'SOC [%]');
        title(axSoc, 'State of charge');
        % --- power
        plot(axPow, s.ts.t_s/60, s.ts.p_batt_kw, 'LineWidth', 0.7);
        yline(axPow, 0, 'k-');
        xlabel(axPow, 'Time [min]'); ylabel(axPow, 'Power [kW]');
        title(axPow, 'Battery power (regen negative)');
        % --- metrics
        m = s.metrics; eb = m.energy_breakdown_kwh;
        tblMetrics.ColumnName = {'Metric', 'Value'};
        tblMetrics.RowName = {};
        rows = {
          'Distance [km]', sprintf('%.1f', m.distance_km);
          'Duration [h]', sprintf('%.2f', m.duration_h);
          'Consumption [Wh/km]', sprintf('%.0f', m.consumption_wh_per_km);
          'Consumption [kWh/100km]', sprintf('%.1f', m.consumption_kwh_per_100km);
          'Battery energy (net) [kWh]', sprintf('%.2f', m.battery_energy_net_kwh);
          'Regenerative recovery [kWh]', sprintf('%.2f', m.regen_recovered_kwh);
          'Friction brake loss [kWh]', sprintf('%.2f', m.friction_loss_kwh);
          'SOC start / end [%]', sprintf('%.0f -> %.1f', m.soc_start*100, m.soc_end*100);
          'SOC drop [pts]', sprintf('%.1f', m.soc_drop_pct);
          'Grid energy [kWh]', sprintf('%.2f', m.grid_kwh);
          'Trip cost [INR]', sprintf('%.0f', m.cost_inr);
          'Range (full charge) [km]', sprintf('%.0f', m.range_full_charge_km);
          'Aerodynamic energy [kWh]', sprintf('%.2f', eb.aero);
          'Rolling energy [kWh]', sprintf('%.2f', eb.rolling);
          'Grade energy, net [kWh]', sprintf('%.2f', eb.grade_net);
          'Kinetic (accel) [kWh]', sprintf('%.2f', eb.accel_kinetic);
          'Auxiliaries [kWh]', sprintf('%.2f', eb.aux);
          'E-drive losses [kWh]', sprintf('%.2f', eb.motor_loss)};
        tblMetrics.Data = rows;
    end

    function setBusy(txt)
        lblStatus.Text = txt;
        drawnow;
    end
end
