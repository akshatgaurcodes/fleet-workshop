from config.settings import database_from_url


def test_database_url_supplies_connection_and_tls_settings():
    database = database_from_url(
        "postgresql://fleet_owner:p%40ss@ep-example.ap-southeast-1.aws.neon.tech/fleet"
        "?sslmode=require&channel_binding=require"
    )

    assert database == {
        "NAME": "fleet",
        "USER": "fleet_owner",
        "PASSWORD": "p@ss",
        "HOST": "ep-example.ap-southeast-1.aws.neon.tech",
        "PORT": "5432",
        "OPTIONS": {"sslmode": "require", "channel_binding": "require"},
    }
