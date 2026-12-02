"""Identify services to follow on the DART corridor and its approaches."""

import datetime as dt
import os
import re
from functools import cache

from dart_trial import STATIONS, service_key
from gtfs_timetables import service_active


def expanded_collection():
    return os.environ.get('EXPANDED_COLLECTION') == 'true'


def timetable_group(index, trip):
    code = (trip.get('trip_short_name') or '').strip()
    if not code or code.upper().startswith('BUS'):
        return None
    route = index['routes'][trip['route_id']]
    name = route['route_long_name'].casefold()
    if route['route_short_name'].strip().upper() == 'DART':
        return 'dart'
    if 'belfast' in name:
        return 'enterprise'
    if 'sligo' in name:
        return 'sligo'
    if 'drogheda/dundalk' in name:
        return 'commuter'
    if any(branch in name for branch in ('maynooth', 'm3 parkway', 'portlaoise')):
        mapping = index['station_mapping']
        if any(mapping.get(stop['stop_id'], {}).get('code') in STATIONS for stop in trip['stops']):
            return 'commuter'
    return None


def classify_services(index):
    groups = {}
    for trip in index['trips'].values():
        group = timetable_group(index, trip)
        if group:
            groups.setdefault(trip['trip_short_name'].strip(), set()).add((trip['service_id'], group))

    @cache
    def scheduled_group(code, date):
        day = dt.date.fromisoformat(date)
        active = {group for calendar, group in groups.get(code, ()) if service_active(index, calendar, day)}
        return next(iter(active)) if len(active) == 1 else None

    def classify(row):
        train_type = (row.get('traintype') or '').strip().upper()
        if train_type == 'BUS':
            return None
        code, date = service_key(row)
        if code.upper().startswith('BUS'):
            return None
        if train_type in {'DART', 'DART10'}:
            return 'dart'
        group = scheduled_group(code, date)
        if group:
            return group
        origin, destination = row.get('origin'), row.get('destination')
        if not (origin and destination):
            message = (row.get('publicmessage') or '').replace('\\n', '\n').splitlines()
            if len(message) < 2:
                return None
            route = re.sub(r'^\d{2}:\d{2}\s*-\s*|\s*\([^()]*mins?[^()]*\)\s*$', '', message[1])
            origin, _, destination = route.partition(' to ')
        endpoints = {origin.strip().casefold(), destination.strip().casefold()}
        if any(endpoint.startswith('belfast') for endpoint in endpoints):
            return 'enterprise'
        if any(endpoint.startswith('sligo') for endpoint in endpoints):
            return 'sligo'
        if any(endpoint.startswith(('dundalk', 'drogheda')) for endpoint in endpoints):
            return 'commuter'
        dublin = {'dublin connolly', 'dublin pearse', 'grand canal dock', 'dun laoghaire', 'bray'}
        western = ('maynooth', 'longford', 'm3 parkway', 'hazelhatch', 'newbridge', 'portlaoise')
        if endpoints & dublin and any(endpoint.startswith(western) for endpoint in endpoints):
            return 'commuter'
        return None

    return classify
