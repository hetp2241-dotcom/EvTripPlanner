function out = simulateBEV(cyc, veh, mode, soc0)
%SIMULATEBEV  Backward-kinematic trip simulation of the BEV.
%
%   out = simulateBEV(cyc, veh, 'Normal', 0.95)
%
%   Longitudinal road load -> single-speed PMSM (loss model) -> inverter ->
%   regenerative braking limits -> NMC battery (OCV + resistance) -> SOC.
%
%   cyc : struct from buildDrivingCycle
%   out : struct with time series (ts) and scalar metrics (metrics)

if nargin < 4; soc0 = 0.95; end
modes = drivingModes();
m = modes.(mode);

t = cyc.t_s(:);
v = max(cyc.v_ms(:), 0);
s = cyc.s_m(:);
grade = cyc.grade_rad(:);
a = [0; diff(v) ./ diff(t)];            % m/s^2 (n-1) + initial 0 -> n
a(end+1) = a(end);                       % hold last value

dt = t(2) - t(1);
n = numel(t);
mas = veh.test_mass_kg; g = veh.gravity;

F.aero  = 0.5 * veh.air_density * veh.cd * veh.frontal_area_m2 * v.^2;
F.roll  = veh.crr * mas * g * cos(grade);
F.grade = mas * g * sin(grade);
F.accel = mas * a;
FReq = F.aero + F.roll + F.grade + F.accel;    % N at the wheels

PWheel = FReq .* v;                            % W
omegaW = v / veh.wheel_radius_m;
omegaM = omegaW * veh.final_drive_ratio;
r = veh.wheel_radius_m; G = veh.final_drive_ratio;
etaFd = veh.final_drive_eff;

soc  = zeros(n,1);
pBatt = zeros(n,1);
iBatt = zeros(n,1);
vTerm = zeros(n,1);
pRegen = zeros(n,1);
pFric  = zeros(n,1);
pMotLoss = zeros(n,1);

socNow = soc0;
capAh = veh.pack_capacity_ah;
pAux = veh.aux_base_w + m.hvac_w;
socMin = socNow;

for k = 1:n
    vk = v(k);
    pw = PWheel(k);

    if pw >= 0
        % ---- traction path -------------------------------------------
        if vk > 0
            pMech = pw / etaFd;
            if omegaM(k) > 1
                torque = pMech / omegaM(k);
            else
                torque = FReq(k) * r / G;
            end
            loss = motorPowerLoss(veh, torque, max(omegaM(k), 0));
            pElec = (pMech + loss) / veh.inverter_eff;
        else
            pElec = pAux;                       % stationary: auxiliaries only
            loss = 0;
        end
    else
        % ---- braking path ---------------------------------------------
        pBrakeWheel = -pw;                       % > 0
        targetWheel = m.regen_frac * pBrakeWheel;
        capElec = regenPowerLimit(veh, vk, socNow) * 1000;
        pMechIn = targetWheel * etaFd;
        if omegaM(k) > 1
            torqueG = pMechIn / omegaM(k);
        else
            torqueG = 0;
        end
        loss = motorPowerLoss(veh, torqueG, max(omegaM(k), 0));
        pGenElec = max(pMechIn - loss, 0) * veh.inverter_eff;
        pRegenElec = min(pGenElec, capElec);
        if pGenElec > 0
            wheelShare = pRegenElec / pGenElec;
        else
            wheelShare = 0;
        end
        pFric(k) = pBrakeWheel - targetWheel * wheelShare;
        pRegen(k) = pRegenElec;
        pElec = -pRegenElec;
    end
    pMotLoss(k) = loss;

    pb = pElec + pAux;
    pBatt(k) = pb;
    cur = packCurrentForPower(veh, pb, socNow);
    iBatt(k) = cur;
    voc = ocvPack(veh, socNow);
    if cur >= 0
        rr = veh.r_discharge_ohm * (1 + veh.r_soc_factor * (1 - socNow));
    else
        rr = veh.r_charge_ohm;
    end
    vTerm(k) = voc - cur * rr;

    socNow = socNow - cur / (3600 * capAh) * dt;
    socNow = min(max(socNow, 0), 1);
    soc(k) = socNow;
    socMin = min(socMin, socNow);
end

% ---- energy accounting ---------------------------------------------------
wh = dt / 3600;
eBattNet = sum(pBatt) * wh;
eBattOut = sum(max(pBatt, 0)) * wh;
eRegen = sum(pRegen) * wh;
eFric = sum(pFric) * wh;
eAero = sum(F.aero .* v) * wh;
eRoll = sum(F.roll .* v) * wh;
eGrade = sum(F.grade .* v) * wh;
eAccel = sum(max(F.accel, 0) .* v) * wh;
eAux = pAux * t(end) * wh;
eMotor = sum(pMotLoss) * wh;

distKm = (s(end) - s(1)) / 1000;
gridKwh = eBattNet / 1000 / veh.charge_efficiency;

metrics = struct();
metrics.mode = mode;
metrics.distance_km = distKm;
metrics.duration_h = t(end) / 3600;
metrics.soc_start = soc0;
metrics.soc_end = soc(n);
metrics.soc_drop_pct = (soc0 - soc(n)) * 100;
metrics.soc_min_pct = socMin * 100;
metrics.battery_energy_net_kwh = eBattNet / 1000;
metrics.battery_energy_out_kwh = eBattOut / 1000;
metrics.regen_recovered_kwh = eRegen / 1000;
metrics.friction_loss_kwh = eFric / 1000;
metrics.consumption_wh_per_km = eBattNet / distKm;
metrics.consumption_kwh_per_100km = eBattNet / 1000 / distKm * 100;
metrics.grid_kwh = gridKwh;
metrics.cost_inr = gridKwh * veh.home_tariff_inr_per_kwh;
metrics.range_full_charge_km = veh.usable_kwh * 1000 / max(eBattNet/distKm, 1);
metrics.energy_breakdown_kwh = struct( ...
    'aero', eAero/1000, 'rolling', eRoll/1000, 'grade_net', eGrade/1000, ...
    'accel_kinetic', eAccel/1000, 'aux', eAux/1000, ...
    'motor_loss', eMotor/1000, 'friction_brake', eFric/1000, ...
    'regen_recovered', eRegen/1000);

ts = struct('t_s', t, 's_m', s, 'v_kmh', v*3.6, ...
    'grade_pct', tand(grade)*100, 'soc_pct', soc*100, ...
    'p_batt_kw', pBatt/1000, 'p_regen_kw', pRegen/1000, ...
    'v_term_v', vTerm, 'i_batt_a', iBatt);

out = struct('ts', ts, 'metrics', metrics);
end

% =========================================================================
function p = motorPowerLoss(veh, torque, omega)
%MOTORPOWERLOSS  PMSM shaft loss: c0 + a*T^2 + b*omega^1.5   [W]
p = veh.motor_loss_c0_w + veh.motor_loss_a * abs(torque)^2 + ...
    veh.motor_loss_b * abs(omega)^1.5;
end

function v = ocvPack(veh, soc)
%OCVPACK  NMC pack open-circuit voltage [V].
soc = min(max(soc, 0), 1);
vCell = interp1(veh.ocv_soc, veh.ocv_v, soc, 'linear', ...
                veh.ocv_v(end));
v = vCell * veh.cells_in_series;
end

function i = packCurrentForPower(veh, p, soc)
%PACKCURRENTFORPOWER  Terminal power [W] -> DC current [A] (+ discharge).
voc = ocvPack(veh, soc);
if p >= 0
    rr = veh.r_discharge_ohm * (1 + veh.r_soc_factor * (1 - soc));
    disc = max(voc^2 - 4*rr*p, 0);
    i = (voc - sqrt(disc)) / (2*rr);
else
    rr = veh.r_charge_ohm;
    disc = voc^2 - 4*rr*p;        % p<0 -> disc > voc^2
    i = (voc - sqrt(disc)) / (2*rr);
end
end

function lim = regenPowerLimit(veh, v, soc)
%REGENPOWERLIMIT  Allowed regen electrical power [kW].
omega = v / veh.wheel_radius_m * veh.final_drive_ratio;
pMech = 0.6 * veh.motor_peak_kw * 1000 * ...
        min(max(omega / veh.motor_base_speed_rad_s, 0.05), 1);
taper = min(max((veh.regen_soc_taper_end - soc) / ...
        (veh.regen_soc_taper_end - veh.regen_soc_taper_start), 0), 1);
lim = min(pMech, veh.regen_power_limit_kw * 1000) * taper / 1000;
end
