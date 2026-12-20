function placed = placeStationsOnRoute(route, stations, maxOffRouteKm)
%PLACESTATIONSONROUTE  Project charging stations onto the route.
%
%   placed = placeStationsOnRoute(route, stations, 20)
%
%   stations : table with columns name, operator, lat, lon, max_kw,
%              price_inr_per_kwh  (e.g. from charging_stations_corridor.csv)
%   placed   : stations within maxOffRouteKm of the route, with route
%              distance s_km added, sorted by s_km.

if nargin < 3; maxOffRouteKm = 20; end
n = height(stations);
cosLat = cosd(mean(route.lat));
sKm = zeros(n,1); off = zeros(n,1);
for k = 1:n
    % nearest route sample (equirectangular metric)
    dx = (route.lon - stations.lon(k)) * cosLat;
    dy = route.lat - stations.lat(k);
    d2 = dx.^2 + dy.^2;
    i = argmin_(d2);
    sKm(k) = route.s_m(i) / 1000;
    off(k) = sqrt(d2(i)) * 111.32;             % km
end
keep = off <= maxOffRouteKm;
placed = stations(keep, :);
placed.s_km = sKm(keep);
[~, order] = sort(placed.s_km);
placed = placed(order, :);
end

function i = argmin_(v)
[~, i] = min(v);
end
