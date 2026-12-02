from django.db import migrations


LOCATIONS = [
    ('01', 'LIM', 27, 96),
    ('02', 'Campus Café', 30, 94),
    ('03', 'Auditorium', 31, 92),
    ('04', 'LIT Engineering', 29, 90),
    ('05', 'LIT Pharmacy', 32, 88),
    ('06', 'LIT Architecture', 28, 87),
    ('07', 'LIT Pharmacy', 30, 85),
    ('08', 'Shri Baldev Raj Mittal Hospital', 34, 82),
    ('09', 'Girls Hostel 1', 40, 80),
    ('10', 'Girls Hostel 2', 46, 79),
    ('11', 'Girls Hostel 3', 43, 77),
    ('12', 'Girls Hostel 4', 38, 78),
    ('13', 'LIT Polytechnic', 40, 75),
    ('14', 'Business Block', 32, 70),
    ('15', 'Lovely Mall', 35, 70),
    ('16', 'Hotel Mgt', 42, 71),
    ('17', 'Mall - II', 36, 65),
    ('18', 'Education', 46, 64),
    ('19', 'Auditorium', 51, 61),
    ('20', 'LSB', 57, 59),
    ('21', 'Girl Hostel 5', 56, 50),
    ('22', 'Girl Hostel 6', 57, 52),
    ('23', 'Auditorium', 48, 56),
    ('24', 'Auditorium', 46, 56),
    ('25', 'Engineering', 48, 53),
    ('26', 'Engineering', 45, 51),
    ('27', 'Engineering', 43, 50),
    ('28', 'Engineering', 40, 51),
    ('29', 'Engineering', 38, 54),
    ('30', 'Chancellor Office', 35, 56),
    ('31', 'Administrative Block', 32, 57),
    ('32', 'Administrative Block', 30, 54),
    ('33', 'Engineering', 28, 52),
    ('34', 'Engineering', 23, 48),
    ('35', 'Engineering', 29, 50),
    ('36', 'Engineering', 25, 47),
    ('37', 'Engineering', 30, 48),
    ('38', 'Engineering', 34, 47),
    ('39', 'STP', 35, 40),
    ('40', 'Store', 37, 39),
    ('41', 'Staff Residence', 42, 43),
    ('42', 'Staff Residence', 46, 42),
    ('43', 'Boys Hostel 1', 53, 31),
    ('44', 'Boys Hostel 2', 55, 29),
    ('45', 'Boys Hostel 3', 57, 31),
    ('46', 'Boys Hostel 4', 61, 29),
    ('47', 'Boys Hostel 5', 40, 20),
    ('48', 'Boys Hostel 6', 45, 28),
    ('49', 'Academic Block', 50, 29),
    ('50', 'Academic Block', 54, 31),
    ('51', 'Academic Block', 18, 30),
    ('52', 'Academic Block', 14, 26),
    ('53', 'Academic Block 1', 9, 23),
    ('54', 'Academic Block 2', 7, 19),
    ('55', 'Academic Block 3', 5, 16),
]


def seed_locations(apps, schema_editor):
    Location = apps.get_model('lostfound', 'Location')
    for number, building, map_x, map_y in LOCATIONS:
        Location.objects.get_or_create(
            code=f'LPU-{number}',
            defaults={
                'building': building,
                'zone': f'Map location {number}',
                'map_x': map_x,
                'map_y': map_y,
            },
        )


class Migration(migrations.Migration):

    dependencies = [
        ('lostfound', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(seed_locations, migrations.RunPython.noop),
    ]
