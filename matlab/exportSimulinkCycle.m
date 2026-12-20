function exportSimulinkCycle(cyc, route, meta, outFile)
%EXPORTSIMULINKCYCLE  Package the driving cycle for Simulink.
%
%   exportSimulinkCycle(cyc, route, meta, 'drivingCycle_pune_mumbai.mat')
%
%   Saves, into a single .mat:
%     DrivingCycle : timeseries object (speed_kmh vs time_s) ready for the
%                    Powertrain Blockset "Driving Cycle Source" block
%                    (set Output units to km/h)
%     cycleSpeed_kmh, cycleTime_s, cycleGrade_rad, cycleDistance_m
%     cycleMeta    : route metadata for provenance
%
%   In Simulink:
%     1. Add the Driving Cycle Source block (Powertrain Blockset),
%        set "Workspace variable" to DrivingCycle (units km/h).
%     2. Feed the speed signal into the vehicle model built with the
%        Virtual Vehicle Composer (see README "Simulink integration").
%
%   Also exports a KML of the route when the Mapping Toolbox is available.

if nargin < 4
    outFile = fullfile(pwd, 'drivingCycle.mat');
end

DrivingCycle = timeseries(cyc.v_kmh, cyc.t_s);
DrivingCycle.Name = 'DrivingCycle';
DrivingCycle.DataInfo.Units = 'km/h';
DrivingCycle.DataInfo.Interpolation = struct('Method', 'linear');

cycleSpeed_kmh = cyc.v_kmh;
cycleTime_s = cyc.t_s;
cycleGrade_rad = cyc.grade_rad;
cycleDistance_m = cyc.s_m;
if exist('meta', 'var'); cycleMeta = meta; else; cycleMeta = struct(); end

save(outFile, 'DrivingCycle', 'cycleSpeed_kmh', 'cycleTime_s', ...
     'cycleGrade_rad', 'cycleDistance_m', 'cycleMeta');
fprintf('[exportSimulinkCycle] %s written (timeseries DrivingCycle, %d pts)\n', ...
        outFile, numel(cycleTime_s));

% ---- optional KML export (Mapping Toolbox: "Exporting Vector Data to KML")
if license('test', 'MAP_Toolbox') && isfield(route, 'lat')
    [p, n, e] = fileparts(outFile); %#ok<ASGLU>
    kmlFile = fullfile(p, [n '.kml']);
    try
        kmlwriteline(kmlFile, route.lat, route.lon, ...
            'Name', sprintf('%s to %s', meta.origin, meta.destination), ...
            'Color', [0 114 178], 'LineWidth', 3, ...
            'Description', 'ev-trip-planner simulated route');
        fprintf('[exportSimulinkCycle] KML route written: %s\n', kmlFile);
    catch ME
        fprintf('[exportSimulinkCycle] KML export skipped: %s\n', ME.message);
    end
end
end
