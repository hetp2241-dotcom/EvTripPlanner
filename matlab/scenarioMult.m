function m = scenarioMult(s, cls)
%SCENARIOMULT  Multiplier of a traffic scenario for a given road class.
if isfield(s.mult, cls)
    m = s.mult.(cls);
else
    m = s.mult.default;
end
end
