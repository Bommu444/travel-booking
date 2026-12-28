# Travel Booking Management System

## Run
    cp .env.example .env      # edit the values
    docker compose up -d --build
Open http://localhost:8000. Logs: `docker compose logs -f`

## Deployment practice, in order
1. Run it with Docker Compose.
2. Push to GitHub and check the Actions build.
3. Push the image to AWS ECR or Azure ACR.
4. Create an EC2 VM with Terraform and run the container.
5. Add HTTPS with a cloud load balancer.
6. Move from SQLite to PostgreSQL (RDS), then deploy on ECS or Kubernetes.
7. Add Prometheus and Grafana monitoring.

## Limits
Payments are simulated. Hotel and transport use fixed internal prices, not live APIs.
Phone numbers are collected but only email is verified. Use one replica while on SQLite.
