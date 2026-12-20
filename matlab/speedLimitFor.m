function v = speedLimitFor(lim, cls)
%SPEEDLIMITFOR  Class -> statutory default limit (km/h) with safe fallback.
if isfield(lim, cls)
    v = lim.(cls);
else
    v = 40;
end
end
