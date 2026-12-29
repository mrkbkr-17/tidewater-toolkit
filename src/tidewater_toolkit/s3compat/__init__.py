"""One engine for S3-compatible storage: AWS S3, LocalStack and, through their own plug-ins, other providers.

It imports only the standard library, the toolkit, and boto3/botocore (only when a real client is made).
The provider plug-ins, each in its own repository, take it from here.

- profiles: a provider as data (address, regions, what it offers, prices as settings, how keys are given).
- access:   clients for a profile's address, each behind the engine's allowed-calls list.
- engine:   list, read back, check, plan (create, change, delete) and apply, on any profile.
- pages:    the shared Overview, bucket list, bucket page and New bucket form, filled from a profile.
- standin:  an S3 stand-in that answers as a provider with that profile would (tests, sample mode).

A feature a provider lacks is said as "not on this provider"; a guardrail it cannot hold is named as a
provider limit. Nothing is faked and nothing is skipped without a word.
"""

from .access import ENGINE_ALLOWED, EndpointAccess, EndpointRefused, check_endpoint
from .engine import Engine, EnginePlan, Recipe
from .profiles import AWS, BUILT_IN, FEATURES, LOCALSTACK, Profile, ProfileError, load_profile, profile_from_dict

__all__ = ["AWS", "BUILT_IN", "ENGINE_ALLOWED", "Engine", "EnginePlan", "EndpointAccess", "EndpointRefused", "FEATURES",
           "LOCALSTACK", "Profile", "ProfileError", "Recipe", "check_endpoint", "load_profile", "profile_from_dict"]
