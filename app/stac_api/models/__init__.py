# Django only discovers the models that are imported here. Without these imports, pgtrigger starts
# before the models are loaded and cannot find their triggers.
from stac_api.models import collection
from stac_api.models import general
from stac_api.models import item
