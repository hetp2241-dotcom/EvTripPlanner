function [modeSims, tableOut] = compareDrivingModes(route, veh, soc0, congestion)
%COMPAREDRIVINGMODES  Simulate Eco / Normal / Sport and tabulate (Advanced 1).
%
%   [modeSims, tableOut] = compareDrivingModes(route, veh, 0.95, 'offpeak')
%
%   Runs the full cycle-construction + simulation per mode and returns a
%   comparison table: Wh/km, kWh/100km, SOC drop, regen, duration, cost.

if nargin < 3; soc0 = 0.95; end
if nargin < 4; congestion = 'offpeak'; end

modeNames = {'Eco', 'Normal', 'Sport'};
modeSims = struct();
rows = cell(numel(modeNames), 7);
for k = 1:numel(modeNames)
    md = modeNames{k};
    cyc = buildDrivingCycle(route, veh, md, congestion);
    sim = simulateBEV(cyc, veh, md, soc0);
    modeSims.(md).cyc = cyc;
    modeSims.(md).sim = sim;
    m = sim.metrics;
    rows(k,:) = {md, round(m.consumption_wh_per_km), ...
        sprintf('%.1f', m.consumption_kwh_per_100km), ...
        sprintf('%.1f', m.soc_drop_pct), ...
        sprintf('%.2f', m.regen_recovered_kwh), ...
        sprintf('%.2f', m.duration_h), sprintf('%.0f', m.cost_inr)};
    fprintf('%-8s %5.2f h  %5.0f Wh/km  SOC end %4.1f %%  cost Rs %.0f\n', ...
        md, m.duration_h, m.consumption_wh_per_km, m.soc_end*100, m.cost_inr);
end
tableOut = cell2table(rows, 'VariableNames', {'Mode', 'Wh_per_km', ...
    'kWh_per_100km', 'SOC_drop_pts', 'Regen_kWh', 'Duration_h', 'Cost_INR'});
disp(tableOut)
end
