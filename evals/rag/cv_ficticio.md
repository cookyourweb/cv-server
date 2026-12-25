# Lucía Ferrer Molina

Ingeniera de software con 9 años de experiencia. Valencia, España. Trabajo en remoto o híbrido.

## Perfil

Desarrolladora full stack especializada en plataformas de reservas y pagos. Me muevo entre el producto y la ingeniería: hablo con negocio, defino el alcance y lo llevo a producción. Lidero equipos pequeños y me gusta enseñar.

## Experiencia

### Tech Lead, ViajaFácil (2021 - actualidad)

Lidero un equipo de cinco personas que mantiene el motor de reservas de hoteles. Migramos el monolito de PHP a servicios en Node.js y TypeScript sobre AWS Lambda. Bajé el tiempo medio de respuesta de la búsqueda de 1,8 segundos a 400 milisegundos con una caché en Redis. Introduje revisiones de código obligatorias y despliegue continuo con GitHub Actions.

Proyecto destacado en ViajaFácil: el rediseño del sistema de disponibilidad. Los hoteles enviaban sus cambios de precio y de plazas en ficheros nocturnos, y la web mostraba habitaciones que ya no existían, con quejas y devoluciones cada fin de semana. Propuse sustituir los ficheros por eventos en tiempo casi real: cada cambio de un hotel entra en una cola de Amazon SQS, un consumidor idempotente lo valida y actualiza DynamoDB, y la caché de búsqueda se invalida solo para ese hotel. Lo desplegamos por fases, empezando por veinte hoteles de prueba y midiendo las reservas fallidas antes de ampliar. Las reservas de habitaciones inexistentes bajaron un 92 % y el coste de infraestructura del sistema se redujo un 35 % al apagar los servidores de procesamiento por lotes.

### Desarrolladora backend, PagoSeguro (2018 - 2021)

Construí la integración con la pasarela de pagos de Stripe y Redsys para comercios. Diseñé el sistema de conciliación nocturna en Python que cuadra los cobros con el banco. Cumplimiento PCI DSS: tokenización de tarjetas y registros de auditoría.

### Desarrolladora web, Agencia Mediterránea (2016 - 2018)

Webs corporativas con WordPress y React para clientes del sector turístico. Maquetación accesible siguiendo WCAG 2.1 AA.

## Formación

Grado en Ingeniería Informática, Universitat Politècnica de València (2016).

Máster en Inteligencia Artificial aplicada, UNED (2023). Trabajo final sobre clasificación de reseñas de hoteles con modelos de lenguaje.

## Habilidades técnicas

TypeScript, Node.js, React, Python, PostgreSQL, Redis, AWS (Lambda, DynamoDB, S3), Docker, Terraform, GitHub Actions.

## Idiomas

Español y valenciano nativos. Inglés C1 (Cambridge Advanced, 2019). Francés B1.

## Otros

Mentora en el programa Adalab para mujeres que se reorientan a la programación. Ponente en la JSDay Valencia 2023 sobre migración de monolitos a serverless.
