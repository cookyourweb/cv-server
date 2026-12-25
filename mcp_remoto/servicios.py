"""Ensamblado de los servicios reales del MCP (J3b): trabajos, ejecutor, limites, identidad y Notion.

Solo se construye cuando el flag esta activo y la configuracion completa (lo pide `montaje.montar`).
Todo lo que toca el mundo (modelo, Notion, cierre de reservas) se puede sustituir: asi la prueba de
punta a punta corre con un generador de mentira y sin red.
"""
import os

import fuente_datos
from mcp_remoto import identidad
from mcp_remoto.ejecutor import Ejecutor
from mcp_remoto.limites import Limites
from mcp_remoto.trabajos import Trabajos
from mcp_remoto.transporte import Servicios


def construir_servicios(motor_fabrica, entorno=None, *, generar=None, buscar_en_notion=None, email_de=None,
                        cerrar=None) -> Servicios:
    entorno = os.environ if entorno is None else entorno
    motor = motor_fabrica()

    def email_principal(usuario_id):
        with motor.begin() as c:
            return identidad.email_principal(c, usuario_id)

    if buscar_en_notion is None:  # the name is historical: it looks in the live store
        def buscar_en_notion(email):
            return fuente_datos.fuente().usuarias.perfil_por_email(email)

    ejecutor = Ejecutor(lambda trabajo_id: trabajos.ejecutar(trabajo_id))
    trabajos = Trabajos(motor.begin, ejecutor, generar=generar, cerrar=cerrar, entorno=entorno)
    return Servicios(trabajos=trabajos, email_de=email_de or email_principal, buscar_en_notion=buscar_en_notion,
                     limites=Limites.desde_entorno(entorno))
