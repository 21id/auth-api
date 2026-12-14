from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request

from app.application.consent import ConsentService
from app.application.device import DeviceService
from app.application.login import LoginService
from app.application.logout import LogoutService


@dataclass(frozen=True, slots=True)
class Services:
    login: LoginService
    consent: ConsentService
    device: DeviceService
    logout: LogoutService


def get_services(request: Request) -> Services:
    services: Services = request.app.state.services
    return services


ServicesDep = Annotated[Services, Depends(get_services)]
