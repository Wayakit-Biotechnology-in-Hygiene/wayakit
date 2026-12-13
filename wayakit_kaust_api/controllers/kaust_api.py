# -*- coding: utf-8 -*-
"""API de reservas para la app de KAUST (ksasystem.wayakit.com/api/v2/...).

Estas 8 rutas vivian dentro de muk_rest/controllers/common.py (agregadas en
2024-2025 por desarrolladores externos). Se movieron aqui SIN cambiar su
logica, sus URLs ni sus respuestas, para poder reemplazar muk_rest por la
version comprada sin perderlas. Siguen usando la autenticacion OAuth2 de MuK
REST (protected=True).

Rutas (prefijo /api/v2):
  GET  /Serviceprovider
  GET  /Services
  POST /services/availableslots
  POST /services/availableslots/daterange/
  POST /services/<int:serviceid>/book
  POST /services/<int:service_id>/cancel/<int:booking_id>
  GET  /customerbookings/<customer_email>
  POST /feedback
"""

import pytz
from dateutil.relativedelta import relativedelta
from datetime import datetime, timedelta
from markupsafe import Markup

from odoo import Command, fields, http
from odoo.http import request

from odoo.addons.muk_rest import core
from odoo.addons.muk_rest.tools.http import build_route


class KaustApiController(http.Controller):

    # ----------------------------------------------------------
    # Components (esquemas de la documentacion Swagger de MuK)
    # ----------------------------------------------------------

    @property
    def API_DOCS_COMPONENTS(self):
        return {
            'schemas': {
                "BookingData": {
                    "type": "object",
                    "properties": {
                        "bookingid": {
                            "type": "string",
                            "description": "The unique identifier for the booking."
                        },
                        "customerkaustid": {
                            "type": "string",
                            "description": "The unique identifier for the customer (KAUST ID)."
                        },
                        "customername": {
                            "type": "string",
                            "description": "The name of the customer."
                        },
                        "totalcostvatinclusive": {
                            "type": "number",
                            "description": "The total cost of the booking, VAT inclusive."
                        },
                        "status": {
                            "type": "string",
                            "enum": ["confirmed", "pending", "canceled"],
                            "description": "The status of the booking."
                        }
                    },
                    "required": ["bookingid", "customerkaustid", "customername", "totalcostvatinclusive", "status"],
                    "description": "Details of the booking including customer information, total cost, and status."
                },
                'Services': {
                    'type': 'object',
                    'properties': {
                        'db': {
                            'type': 'string',
                        },
                        'uid': {
                            'type': 'integer',
                        },
                        'username': {
                            'type': 'string',
                        },
                        'name': {
                            'type': 'string',
                        },
                        'partner_id': {
                            'type': 'integer',
                        },
                        'company_id': {
                            'type': 'integer',
                        },
                        'user_context': {
                            '$ref': '#/components/schemas/UserContext',
                        },
                    },
                    'additionalProperties': True,
                    'description': 'Information about the current session.'
                },
                'CancelBooking': {
                    'bookingid': 41,
                    'customerkaustid': 'KAUST98765',
                    'customername': 'John Doe',
                    'status': 'cancel',
                    'totalcostvatinclusive': 1000,
                },
                'ReviewBooking': {
                    'bookingid': 41,
                    'customerkaustid': 'KAUST98765',
                    'customername': 'John Doe',
                    'status': 'cancel',
                    'totalcostvatinclusive': 1000,
                },
                'Feedback': {
                    'bookingid': 41,
                    'customerkaustid': 'KAUST98765',
                    'customername': 'John Doe',
                    'status': 'cancel',
                    'totalcostvatinclusive': 1000,
                },
                "AvailableSlots": {
                    "type": "object",
                    "properties": {
                        "from": {
                            "type": "string",
                            "format": "date-time"
                        },
                        "to": {
                            "type": "string",
                            "format": "date-time"
                        }
                    },
                    "description": "Available time slots for booking."
                },
                "AvailableSlotsRange": {
                    "type": "object",
                    "properties": {
                        "from": {
                            "type": "string",
                            "format": "date-time"
                        },
                        "to": {
                            "type": "string",
                            "format": "date-time"
                        }
                    },
                    "description": "Available time slots for booking."
                },
                "ServiceData": {
                    "type": "object",
                    "properties": {
                        "serviceprovider": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "name": {
                                        "type": "string"
                                    },
                                    "description": {
                                        "type": "string"
                                    },
                                    "phonenumber": {
                                        "type": "string",
                                        "pattern": "^\\+?[0-9]{10,15}$"
                                    },
                                    "Termsandconditions": {
                                        "type": "string"
                                    },
                                    "Paymentoptions": {
                                        "type": "string",
                                        "enum": ["Card reader", "Online Payment", "STC Pay"]
                                    }
                                },
                                "required": ["name", "description", "phonenumber", "Termsandconditions",
                                             "Paymentoptions"]
                            }
                        },
                        "servicehours": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "dayoftheweek": {
                                        "type": "string",
                                        "enum": ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
                                                 "Saturday"]
                                    },
                                    "Opentime": {
                                        "type": "string",
                                        "pattern": "^(0?[1-9]|1[0-2]):[0-5][0-9] ?(am|pm)$"
                                    },
                                    "Closetime": {
                                        "type": "string",
                                        "pattern": "^(0?[1-9]|1[0-2]):[0-5][0-9] ?(am|pm)$"
                                    }
                                },
                                "required": ["dayoftheweek", "Opentime", "Closetime"]
                            }
                        },
                        "specialdays": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "startdate": {
                                        "type": "string",
                                        "pattern": "^([0-2][0-9]|3[0-1])(0[1-9]|1[0-2])\\d{4}$"
                                    },
                                    "enddate": {
                                        "type": "string",
                                        "pattern": "^([0-2][0-9]|3[0-1])(0[1-9]|1[0-2])\\d{4}$"
                                    },
                                    "isaholiday": {
                                        "type": "string",
                                        "enum": ["Yes", "No"]
                                    },
                                    "opentime": {
                                        "type": "string",
                                        "pattern": "^(0?[1-9]|1[0-2]):[0-5][0-9] ?(am|pm)?$",
                                        "nullable": True
                                    },
                                    "closetime": {
                                        "type": "string",
                                        "pattern": "^(0?[1-9]|1[0-2]):[0-5][0-9] ?(am|pm)?$",
                                        "nullable": True
                                    },
                                    "reason": {
                                        "type": "string",
                                        "nullable": True
                                    }
                                },
                                "required": ["startdate", "enddate", "isaholiday"]
                            }
                        }
                    },
                    "required": ["serviceprovider", "servicehours", "specialdays"]
                },
            }
        }

    # Wayakit custom API's

    # 1. Fetch Provider info
    @core.http.rest_route(
        routes=build_route('/Serviceprovider'),
        methods=['GET'],
        protected=True,
        docs=dict(
            tags=['Common'],
            summary='Serviceprovider Inf.',
            description='Serviceprovider Inf.',
            responses={
                '200': {
                    'description': 'Serviceprovider Info',
                    'content': {
                        'application/json': {
                            'schema': {
                                '$ref': '#/components/schemas/ServiceData'
                            },
                            'example': {
                                "serviceprovider": [
                                    {
                                        "name": "<value1>",
                                        "description": "<name1>",
                                        "phonenumber": "<phone number>",
                                        "Termsandconditions": "<T&C in html format or public URL>",
                                        "Paymentoptions": "<Card reader, Online Payment, STC Pay>"
                                    }
                                ],
                                "servicehours": [
                                    {
                                        "dayoftheweek": "Sunday",
                                        "Opentime": "8:00 am",
                                        "Closetime": "8:00 pm"
                                    },
                                    {
                                        "dayoftheweek": "Monday",
                                        "Opentime": "8:00 am",
                                        "Closetime": "8:00 pm"
                                    },
                                    {
                                        "dayoftheweek": "<value1>",
                                        "Opentime": "<value2>",
                                        "Closetime": "<value3>"
                                    },
                                    {
                                        "dayoftheweek": "<value1>",
                                        "Opentime": "<value2>",
                                        "Closetime": "<value3>"
                                    },
                                    {
                                        "dayoftheweek": "<value1>",
                                        "Opentime": "<value2>",
                                        "Closetime": "<value3>"
                                    },
                                    {
                                        "dayoftheweek": "Friday",
                                        "Opentime": "1:30 pm",
                                        "Closetime": "11:59 pm"
                                    },
                                    {
                                        "dayoftheweek": "<value1>",
                                        "Opentime": "<value2>",
                                        "Closetime": "<value3>"
                                    }
                                ],
                                "specialdays": [
                                    {
                                        "startdate": "<DDMMYYYY>",
                                        "enddate": "<DDMMYYYY>",
                                        "isaholiday": "Yes",
                                        "opentime": " ",
                                        "closetime": " ",
                                        "reason": " "
                                    },
                                    {
                                        "startdate": "<DDMMYYYY>",
                                        "enddate": "<DDMMYYYY>",
                                        "isaholiday": "No",
                                        "opentime": " 10:00 am",
                                        "closetime": " 4:00 pm",
                                        "reason": "Ramadan Hours"
                                    }
                                ]
                            }
                        }
                    }
                }
            },
            default_responses=['400', '401', '500'],
        ),
    )
    def get_service_provider(self, **kw):
        provider_companies = request.env['res.company'].sudo().search([('is_service_provider', '=', True)])
        service_hours = []
        special_hours = []
        service_providers = []

        for company in provider_companies:
            service_providers.append({
                "id" : company.id,
                "name": company.name or "",
                "description": company.description or "",
                "phonenumber": company.phone or "",
                "Termsandconditions": company.terms_and_conditions_url or "",
            })

            if company.working_schedule_id:
                for day in company.working_schedule_id.attendance_ids:
                    open_time = self._convert_time_to_string(day.hour_from) or ""
                    close_time = self._convert_time_to_string(day.hour_to) or ""

                    service_hours.append({
                        "dayoftheweek": day.name or "",
                        "Opentime": open_time,
                        "Closetime": close_time
                    })

                for leave in company.working_schedule_id.global_leave_ids:
                    start_date = leave.date_from.strftime("%d%m%Y") or ""
                    end_date = leave.date_to.strftime("%d%m%Y") or ""
                    open_time = leave.date_from.strftime("%I:%M %p")
                    close_time = leave.date_to.strftime("%I:%M %p")
                    if fields.datetime.today() <= leave.date_to:
                        special_hours.append({
                            "startdate": start_date,
                            "enddate": end_date,
                            "isaholiday": "Yes" if leave.work_entry_type_id.is_leave else "No",
                            "opentime": open_time if not leave.work_entry_type_id.is_leave else "",
                            "closetime": close_time if not leave.work_entry_type_id.is_leave else "",
                            "reason": leave.name or ""
                        })

            if company.working_schedule_specialdays_id:
                open_time = self._convert_time_to_string(company.working_schedule_specialdays_id.open_time) or ""
                close_time = self._convert_time_to_string(company.working_schedule_specialdays_id.close_time) or ""
                start_date = (company.working_schedule_specialdays_id.start_date and company.working_schedule_specialdays_id.start_date.strftime("%d%m%Y")) or ""
                end_date = (company.working_schedule_specialdays_id.end_date and company.working_schedule_specialdays_id.end_date.strftime("%d%m%Y")) or ""

                special_hours.append({
                    "startdate": start_date,
                    "enddate": end_date,
                    "isaholiday": "No",
                    "opentime": open_time,
                    "closetime": close_time,
                    "reason": company.working_schedule_specialdays_id.name or ""
                })
                for leave in company.working_schedule_specialdays_id.global_leave_ids:
                    start_date = leave.date_from.strftime("%d%m%Y")
                    end_date = leave.date_to.strftime("%d%m%Y")
                    open_time = leave.date_from.strftime("%I:%M %p")
                    close_time = leave.date_to.strftime("%I:%M %p")
                    if fields.datetime.today() <= leave.date_to:
                        special_hours.append({
                            "startdate": start_date,
                            "enddate": end_date,
                            "isaholiday": "Yes" if leave.work_entry_type_id.is_leave else "No",
                            "opentime": open_time if not leave.work_entry_type_id.is_leave else "",
                            "closetime": close_time if not leave.work_entry_type_id.is_leave else "",
                            "reason": leave.name or ""
                        })
        return request.make_json_response({
            "serviceprovider": service_providers,
            "servicehours": service_hours,
            "specialdays": special_hours})


    # 2. GET: Fetch Services info

    @core.http.rest_route(
        routes=build_route('/Services'),
        methods=['GET'],
        protected=True,
        docs=dict(
            tags=['Common'],
            summary='Fetch Services Info',
            description='Returns the available services info.',
            responses={
                '200': {
                    'description': 'Services Info',
                    'content': {
                        'application/json': {
                            'schema': {
                                '$ref': '#/components/schemas/Services'
                            },
                            'example': {
                                'db': 'mydb',
                                'user_id': 2,
                                'company_id': 1,
                                'user_context': {
                                    'lang': 'en_US',
                                    'tz': 'Europe/Vienna',
                                    'uid': 2
                                },
                            }
                        }
                    }
                }
            },
            default_responses=['400', '401', '500'],
        ),
    )
    def get_services(self, **kw):
        services = request.env['appointment.type'].sudo().search([('api_service', '=', True)])
        data = []
        # vehicleuse = [{
        #     "vehicleuseid": '1',
        #     "vehicleusename": 'Personal'
        # },
        #     {
        #         "vehicleuseid": '2',
        #         "vehicleusename": 'Business'
        #     }
        # ]
        for service in services:
            extras = []
            vehicletype = []
            vehiclesubtype = []
            questions = []
            if service.product_tmpl_id:
                for variant in service.product_tmpl_id.product_variant_ids:
                    # if service.product_id != variant:
                    total_included = variant.taxes_id.compute_all(variant.lst_price, product=variant).get(
                        'total_included')
                    if total_included:
                        total_included = float(format(total_included, '.2f'))
                    else:
                        total_included = 0.0
                    extras.append({
                        "extrasid": variant.id,
                        "extrasname": " ".join(variant.product_template_variant_value_ids.mapped("name")),
                        "slottimeinminutes": str(int(variant.duration * 60)),
                        "pricevatinclusive": total_included,
                    })
            for question in service.question_ids:
                if question.api_question:
                    answers = []
                    if question.answer_ids:
                        for answer in question.answer_ids:
                            answers.append(answer.name)

                    questions.append({
                        "name" : question.name,
                        "required" : question.question_required,
                        "type" : question.question_type,
                        'answers': answers
                    })


            # for service_type in service.service_type:
            #     vehicletype.append({
            #         "vehicletypeid": service_type.id,
            #         "vehicletypename":  service_type.vehicle_type if service_type.vehicle_type else service_type.service_type
            #     })
            #
            #     for subtype in service_type.sub_type_ids:
            #         if subtype.inclusive_tax_price:
            #             rounded_price = format(subtype.inclusive_tax_price, '.2f')
            #         else:
            #             rounded_price = 0.00
            #         vehiclesubtype.append({
            #             "vehicletypeid": service_type.id,
            #             "vehiclesubtypeid": subtype.id,
            #             "vehiclesubtypename": subtype.name,
            #             "pricevatinclusive": rounded_price
            #         })
            slot_time_in_min = int(service.appointment_duration * 60)
            data.append({
                "serviceid": service.id or "",
                "servicename": service.name or "",
                "description": service.api_description or "",
                "slottimeinminutes": str(slot_time_in_min),
                # "vehicletype": vehicletype,
                # "vehicleuse": vehicleuse,
                # "vehiclesubtype": vehiclesubtype,
                "extrasid": extras,
                "questions": questions,
            })
        return request.make_json_response({
            "services": data})


    # 3. Fetch service slot duration

    @core.http.rest_route(
        routes=build_route('/services/availableslots'),
        methods=['POST'],
        protected=True,
        docs=dict(
            tags=['Common'],
            summary='Get Available Slots',
            description='Returns the available slots.',
            responses={
                '200': {
                    'description': 'Available Slots',
                    'content': {
                        'application/json': {
                            'schema': {
                                '$ref': '#/components/schemas/AvailableSlots'
                            },
                            'example': {
                                "availableslots": [
                                    {
                                        "from": "2024-09-27T09:00:00+03:00",
                                        "to": "2024-09-27T10:00:00+03:00"
                                    }
                                ]
                            }
                        }
                    }
                }
            },
            default_responses=['400', '401', '500'],
        ),
    )
    def get_available_slots(self, **kw):
        service_id = kw.get('serviceid')
        extras_ids = kw.get('extrasid')
        date = kw.get('Date')
        if service_id and date:
            date = datetime.strptime(date, '%d%m%Y').date()
            appointment_type_id = request.env['appointment.type'].sudo().browse(service_id).exists()

            if appointment_type_id:
                total_duration = appointment_type_id.appointment_duration

                product_varients_ids = appointment_type_id.product_tmpl_id.product_variant_ids.browse(extras_ids).exists()
                if (product_varients_ids):
                    total_duration += sum(product_varients_ids.mapped('duration'))
                total = appointment_type_id.appointment_duration
                appointment_type_id.appointment_duration = total_duration
                tinmezone = appointment_type_id.appointment_tz
                slots = appointment_type_id._get_appointment_slots(
                    tinmezone,
                )
                new_slots = next(
                    (day.get('slots') for month in slots for week in month.get('weeks') for day in week
                     if day.get('day') == date and day.get('slots')), []
                )
                appointment_type_id.appointment_duration = total
                if new_slots:
                    availableslots = []
                    timezone = pytz.timezone(tinmezone)

                    for slot in new_slots:
                        from_time = datetime.strptime(slot['datetime'], '%Y-%m-%d %H:%M:%S')
                        from_time = timezone.localize(from_time)
                        slot_duration = float(slot['slot_duration'])
                        to_time = from_time + timedelta(hours=slot_duration)

                        availableslots.append({
                            'from': from_time.isoformat(),
                            'to': to_time.isoformat()
                        })
                    return request.make_json_response({
                        "availableslots": availableslots})
                else:
                    return "no slots is available"
            else:
                return "no service is available for this id"
        else:
            return "no service id or date is given"



    def _convert_time_to_string(self, hour_float):
        # Convert float (e.g., 8.0) to string time format (e.g., '8:00 am')
        hours = int(hour_float)
        minutes = int((hour_float - hours) * 60)
        am_pm = 'am' if hours < 12 else 'pm'
        if hours == 0:
            hours = 12
        elif hours > 12:
            hours -= 12
        return f"{hours}:{minutes:02d} {am_pm}"

    # 4. Make a booking

    @core.http.rest_route(
        routes=build_route('/services/<int:serviceid>/book'),
        methods=['POST'],
        protected=True,
        docs=dict(
            tags=['Common'],
            summary='Booking Data.',
            description='Booking Data.',
            responses={
                '200': {
                    'description': 'Booking Data',
                    'content': {
                        'application/json': {
                            'schema': {
                                '$ref': '#/components/schemas/BookingData'
                            },
                            'example': {

                            }
                        }
                    }
                }
            },
            default_responses=['400', '401', '500'],
        ),
    )
    def book_appointment(self, **kw):
        customer_kaust_id = kw.get('customerkaustid')
        customer_name = kw.get('customername')
        customer_email = kw.get('customeremail')
        customer_phone = kw.get('customerphone')
        service_id = kw.get('serviceid')
        total_cost_vat_inclusive = kw.get('totalcostvatinclusive')
        # extra_ids = kw.get('extrasid') or []
        extra_ids = kw.get('extrasid')
        extra_id_list = [item['id'] for item in extra_ids if isinstance(item, dict) and 'id' in item] if isinstance(extra_ids, list) else []
        slot_info = kw.get('slot', [])
        Date = kw.get('Date')
        questions = kw.get('questions', [])

        # Initialize variables that might be used later
        meeting = None
        order = None
        date_from = None
        date_to = None

        # Build HTML list safely
        html_list = "<ul>"
        html_list += f"<li>customer name: {customer_name or ''}</li>"
        html_list += f"<li>customer email: {customer_email or ''}</li>"
        html_list += f"<li>customer phone: {customer_phone or ''}</li>"
        html_list += f"<li>customer kaust_id: {customer_kaust_id or ''}</li>"

        # Safe iteration over questions
        if questions:
            for q in questions:
                if isinstance(q, dict) and 'name' in q and 'answers' in q:
                    html_list += f"<li>{q['name']}: {q['answers']}</li>"

        if extra_id_list:
            # Batch fetch all products at once (more efficient)
            products = request.env['product.product'].browse(extra_id_list).exists()
            product_names = {product.id: product.product_template_variant_value_ids.name for product in products}

            # Build HTML list
            for item in extra_ids:
                if isinstance(item, dict) and 'id' in item and 'quantity' in item:
                    product_id = item['id']
                    quantity = item['quantity']

                    if product_id in product_names:
                        product_name = product_names[product_id]
                        html_list += f"<li>{product_name}: {quantity}</li>"
        html_list += "</ul>"

        # Validate required fields
        if not service_id:
            return {"status": "error", "message": "Service ID is required."}

        # Validate and parse slot information
        if not slot_info or not isinstance(slot_info, list) or len(slot_info) == 0:
            return {"status": "error", "message": "Slot information is required."}

        try:
            first_slot = slot_info[0]
            if not isinstance(first_slot, dict) or 'from' not in first_slot or 'to' not in first_slot:
                return {"status": "error", "message": "Invalid slot format."}

            slot_from = datetime.fromisoformat(first_slot.get('from'))
            slot_to = datetime.fromisoformat(first_slot.get('to'))
        except (ValueError, TypeError, AttributeError) as e:
            return {"status": "error", "message": f"Invalid slot datetime format: {str(e)}"}

        # Calculate duration
        duration = slot_to - slot_from
        duration_in_hours = duration.total_seconds() / 3600 if duration else 0

        # Validate service
        appointment_type_id = request.env['appointment.type'].sudo().browse(service_id).exists()
        if not appointment_type_id:
            return {"status": "error", "message": "Invalid service ID."}

        # Process timezone and dates
        timezone = appointment_type_id.appointment_tz or 'UTC'
        start_date1 = fields.Datetime.to_string(slot_from)

        try:
            tz_session = pytz.timezone(timezone)
            date_from = tz_session.localize(fields.Datetime.from_string(start_date1)).astimezone(pytz.utc).replace(
                tzinfo=None)
            date_to = date_from + relativedelta(hours=duration_in_hours)
        except Exception as e:
            return {"status": "error", "message": f"Timezone processing error: {str(e)}"}

        # Find or create partner
        partner = request.env['res.partner'].sudo().search([('customer_kaust_id', '=', customer_kaust_id)], limit=1)
        if not partner:
            partner = request.env['res.partner'].sudo().create({
                'name': customer_name or 'Unknown',
                'customer_kaust_id': customer_kaust_id,
                'email': customer_email or '',
                'phone': customer_phone or '',
            })

        # Initialize other variables
        asked_capacity = 1
        booking_line_values = []
        description = html_list
        duration = duration_in_hours
        appointment_invite = request.env['appointment.invite'].sudo().browse(-1).exists()
        name = partner.name
        customer = partner

        # Validate staff user exists
        if not appointment_type_id.staff_user_ids:
            return {"status": "error", "message": "No staff user assigned to this service."}

        staff_user = appointment_type_id.staff_user_ids[0]
        answer_input_values = []
        guests = None

        # Process duration and slots
        total_duration = appointment_type_id.appointment_duration
        product_varients_ids = request.env['product.product'].browse(extra_id_list).exists()
        if product_varients_ids:
            total_duration += sum(product_varients_ids.mapped('duration'))

        total = appointment_type_id.appointment_duration
        appointment_type_id.appointment_duration = total_duration

        # Parse Date safely
        if Date:
            try:
                Date = datetime.strptime(Date, '%d%m%Y').date()
            except ValueError as e:
                return {"status": "error", "message": f"Invalid date format: {str(e)}"}

        # Get slots
        try:
            slots = appointment_type_id._get_appointment_slots(timezone)
            appointment_type_id.appointment_duration = total

            slots = next(
                (day.get('slots') for month in slots for week in month.get('weeks') for day in week
                 if day.get('day') == date_from.date() and day.get('slots')), []
            )

            matching_slot = next(
                (
                    slot for slot in slots
                    if slot.get('datetime') and
                       tz_session.localize(datetime.strptime(slot['datetime'], '%Y-%m-%d %H:%M:%S')) == slot_from and
                       tz_session.localize(datetime.strptime(slot['datetime'], '%Y-%m-%d %H:%M:%S')) + timedelta(
                    hours=total_duration) == slot_to
                ),
                None
            )
        except Exception as e:
            return {"status": "error", "message": f"Error processing slots: {str(e)}"}

        if not matching_slot:
            return {"status": "error", "message": "Slot not found for the given date or time."}

        # Create meeting
        try:
            meeting = request.env['calendar.event'].with_context(
                mail_notify_author=True,
                mail_create_nolog=True,
                mail_create_nosubscribe=True,
            ).sudo().create({
                'appointment_answer_input_ids': [Command.create(vals) for vals in answer_input_values],
                **appointment_type_id._prepare_calendar_event_values(
                    asked_capacity, booking_line_values, description, duration,
                    appointment_invite, guests, name, customer, staff_user, date_from, date_to
                )
            })
        except Exception as e:
            return {"status": "error", "message": f"Error creating meeting: {str(e)}"}

        # Create order if needed
        if appointment_type_id.product_tmpl_id:
            try:
                order_line_vals = []
                for product in extra_ids:
                    product_id = product.get('id')
                    product_variant = request.env['product.product'].browse(product_id).exists()
                    if product_variant:
                        # unit_price = product_variant.taxes_id.compute_all(
                        #     product_variant.lst_price,
                        #     product=product_variant
                        # ).get('total_included', 0)
                        order_line_vals.append((0, 0, {
                            'product_id': product_id,
                            # 'price_unit': unit_price,
                            'product_uom_qty': product.get('quantity') or 1
                        }))

                SaleOrder = request.env['sale.order']
                if meeting and hasattr(meeting, 'opportunity_id') and meeting.opportunity_id:
                    order_ctx = meeting.opportunity_id.action_sale_quotations_new().get('context', {})
                    order_vals = {
                        'opportunity_id': order_ctx.get('default_opportunity_id'),
                        'origin': order_ctx.get('default_origin'),
                        'partner_id': order_ctx.get('default_partner_id'),
                        'campaign_id': order_ctx.get('default_campaign_id'),
                        'medium_id': order_ctx.get('default_medium_id'),
                        'source_id': order_ctx.get('default_source_id'),
                        'tag_ids': order_ctx.get('default_tag_ids'),
                        'team_id': order_ctx.get('default_team_id'),
                        'user_id': order_ctx.get('default_user_id'),
                        'company_id': order_ctx.get('default_company_id'),
                        'order_line': order_line_vals,
                    }
                    order = SaleOrder.create(order_vals)
            except Exception as e:
                # Log the error but don't fail the entire booking
                print(f"Warning: Could not create order: {str(e)}")

        # Update meeting with additional information
        try:
            if meeting:
                meeting.sudo().write({
                    'booking_date': Date if Date else None,
                    'total_cost_vat_inclusive': total_cost_vat_inclusive,
                    'extra_ids': [(6, 0, extra_id_list)],
                    'sale_order_id': order.id if order else False,
                })
        except Exception as e:
            return {"status": "error", "message": f"Error updating meeting: {str(e)}"}

        # Return success response
        return request.make_json_response({
            "bookingid": meeting.id if meeting else "",
            "customerkaustid": customer_kaust_id,
            "customername": partner.name if partner else "",
            "totalcostvatinclusive": total_cost_vat_inclusive,
            "status": "confirmed"
        })

    # 5. Cancel a booking

    @core.http.rest_route(
        routes=build_route('/services/<int:service_id>/cancel/<int:booking_id>'),
        methods=['POST'],
        protected=True,
        docs=dict(
            tags=['Common'],
            summary='Cancel the Appointment',
            description='Cancel the Appointment.',
            responses={
                '200': {
                    'description': 'Services Info',
                    'content': {
                        'application/json': {
                            'schema': {
                                '$ref': '#/components/schemas/CancelBooking'
                            },
                            'example': {
                                'bookingid': 41,
                                'customerkaustid': 'KAUST98765',
                                'customername': 'John Doe',
                                'status': 'cancel',
                                'totalcostvatinclusive': 1000,
                            }
                        }
                    }
                }
            },
            default_responses=['400', '401', '500'],
        ),
    )
    def cancel_booking(self, service_id, booking_id):
        event = request.env['calendar.event'].sudo().search([('id', '=', booking_id),
                                                            ('appointment_type_id', '=', service_id)], limit=1)
        partner = event.appointment_booker_id
        if event and partner:
            if fields.Datetime.from_string(
                    event.allday and event.start_date or event.start) < datetime.now() + timedelta(
                    hours=event.appointment_type_id.min_cancellation_hours):
                status = "It's too late to cancel online, please contact the attendees another way if you really can't make it."
            else:
                event.with_context(mail_notify_author=True).sudo().action_cancel_meeting([partner.id])
                status = 'cancel'
                if event.sale_order_id:
                    try:
                        sale_order = event.sale_order_id
                        cancel_wizard = request.env['sale.order.cancel'].create({
                            'order_id': sale_order.id
                        })
                        # Call the cancel+email action
                        cancel_wizard.action_cancel()
                    except Exception as e:
                        # Return the error as a response
                        status = str(e)

        else:
            status = 'Booking not found'
        return request.make_json_response({
            'bookingid': booking_id,
            'customerkaustid': partner.customer_kaust_id if partner and partner.customer_kaust_id else '',
            'customername': partner.name if partner else '',
            'status': status,
            'totalcostvatinclusive': event.total_cost_vat_inclusive if event else 0.0
        })


    # 6. Review user booking's

    @core.http.rest_route(
        routes=build_route('/customerbookings/<customer_email>'),
        methods=['GET'],
        protected=True,
        docs=dict(
            tags=['Common'],
            summary='Review user bookings',
            description='Review user booking',
            responses={
                '200': {
                    'description': 'Services Info',
                    'content': {
                        'application/json': {
                            'schema': {
                                '$ref': '#/components/schemas/ReviewBooking'
                            },
                            'example': {
                                'bookingid': 41,
                                'customerkaustid': 'KAUST98765',
                                'customername': 'John Doe',
                                'status': 'cancel',
                                'totalcostvatinclusive': 1000,
                            }
                        }
                    }
                }
            },
            default_responses=['400', '401', '500'],
        ),
    )
    def review_booking(self, customer_email):
        partner = request.env['res.partner'].sudo().search([('email', '=',customer_email )], limit=1)
        data = []
        if partner:
            events = request.env['calendar.event'].sudo().search([
                        ('appointment_booker_id', '=', partner.id),
                        ('active', 'in', [True, False])
                    ])
            for event in events:
                timezone = event.appointment_type_id.appointment_tz
                timezone = pytz.timezone(timezone)
                from_time = timezone.localize(event.start)
                to_time = timezone.localize(event.stop)
                slot =[{
                    'from' : from_time.isoformat(),
                    'to': to_time.isoformat()
                }]
                date = event.booking_date.strftime("%d%m%Y") if event.booking_date else ''
                extras_name = ', '.join(event.extra_ids.mapped('product_template_variant_value_ids.name'))
                # vehicle_use_name = 'Personal' if event.vehicle_use_id == 1 else 'Business' if event.vehicle_use_id == 2 else ""
                status = 'cancel'
                if event.active:
                    status = 'active'
                    if event.sale_order_id and event.sale_order_id.invoice_ids.filtered(
                            lambda inv: inv.state == 'posted'):
                        status = 'complete'
                data.append({
                    'bookingid': event.id,
                    'servicename': event.appointment_type_id.name if event.appointment_type_id else "",
                    # 'vehicletypename': event.vehicle_type_id.name if event.vehicle_type_id else "",
                    # 'vehicleusename': vehicle_use_name,
                    # 'vehiclesubtypename': event.service_type_id.name if event.service_type_id else "",
                    'extrasname': extras_name,
                    'totalcostvatinclusive': event.total_cost_vat_inclusive,
                    'Date': date,
                    'slot' : slot,
                    'status' : status
                })
        else:
            return 'No customer found for this email'
        return request.make_json_response({
            'userrequests': data
        })

    # 7. Update user feedback

    @core.http.rest_route(
        routes=build_route('/feedback'),
        methods=['POST'],
        protected=True,
        docs=dict(
            tags=['Common'],
            summary='Get User Feedback',
            description='Get User Feedback',
            responses={
                '200': {
                    'description': 'Services Info',
                    'content': {
                        'application/json': {
                            'schema': {
                                '$ref': '#/components/schemas/Feedback'
                            },
                            'example': {
                                'bookingid': 41,
                                'customerkaustid': 'KAUST98765',
                                'customername': 'John Doe',
                                'status': 'cancel',
                                'totalcostvatinclusive': 1000,
                            }
                        }
                    }
                }
            },
            default_responses=['400', '401', '500'],
        ),
    )
    def update_user_feedback(self, **kw ):
        booking_id = kw.get('bookingid')
        comments = kw.get('Comments')
        rating = kw.get('Ratings')
        name = kw.get('customername')
        kaust_id = kw.get('customerkaustid')
        status = ''
        if booking_id:
            event = request.env['calendar.event'].sudo().browse(booking_id).exists()
            if event:
                event.sudo().write({
                    'customer_rating': rating,
                    'customer_feedback': comments,
                })
                status = 'User Feedback submitted successfully.'
                event.sudo().message_post(
                    body=Markup(f"Customer name: {name or ''} <br>"
                                 f"Customer kaust id: {kaust_id or ''} <br>"
                                 f"Rating: {rating or ''} <br>"
                                 f"Comment: {comments or ''} <br>"),
                    subject="Feedback",
                    message_type='comment'
                )
            else:
                status = 'No booking found with given Id'
        return request.make_json_response({
            'bookingid': booking_id ,
            'status': status
        })




    # 8. Fetch service slot duration with date range

    @core.http.rest_route(
        routes=build_route('/services/availableslots/daterange/'),
        methods=['POST'],
        protected=True,
        docs=dict(
            tags=['Common'],
            summary='Get Available Slots',
            description='Returns the available slots.',
            responses={
                '200': {
                    'description': 'Available Slots',
                    'content': {
                        'application/json': {
                            'schema': {
                                '$ref': '#/components/schemas/AvailableSlotsRange'
                            },
                            'example': {
                                "availableslots": [
                                    {
                                        "from": "2024-09-27T09:00:00+03:00",
                                        "to": "2024-09-27T10:00:00+03:00"
                                    }
                                ]
                            }
                        }
                    }
                }
            },
            default_responses=['400', '401', '500'],
        ),
    )
    def get_available_slots_daterange(self, **kw):
        service_id = kw.get('serviceid')
        extras_ids = kw.get('extrasid')
        start_date_str = kw.get('startDate')
        end_date_str = kw.get('endDate')

        if service_id and start_date_str and end_date_str:
            try:
                start_date = datetime.strptime(start_date_str, '%d%m%Y').date()
                end_date = datetime.strptime(end_date_str, '%d%m%Y').date()
            except ValueError:
                return "Invalid date format. Expected: ddmmyyyy"

            if start_date > end_date:
                return "Start date cannot be after end date"

            appointment_type_id = request.env['appointment.type'].sudo().browse(service_id).exists()

            if appointment_type_id:
                total_duration = appointment_type_id.appointment_duration

                product_varients_ids = appointment_type_id.product_tmpl_id.product_variant_ids.browse(
                    extras_ids).exists()
                if (product_varients_ids):
                    total_duration += sum(product_varients_ids.mapped('duration'))
                total = appointment_type_id.appointment_duration
                appointment_type_id.appointment_duration = total_duration
                tinmezone = appointment_type_id.appointment_tz
                slots = appointment_type_id._get_appointment_slots(
                    tinmezone,
                )

                # Generate list of dates in range
                date_range = []
                current_date = start_date
                while current_date <= end_date:
                    date_range.append(current_date)
                    current_date += timedelta(days=1)

                # Collect all slots from all dates in the range
                all_slots = []
                for target_date in date_range:
                    date_slots = next(
                        (day.get('slots') for month in slots for week in month.get('weeks') for day in week
                         if day.get('day') == target_date and day.get('slots')), []
                    )
                    if date_slots:
                        all_slots.extend(date_slots)

                appointment_type_id.appointment_duration = total

                if all_slots:
                    availableslots = []
                    timezone = pytz.timezone(tinmezone)

                    for slot in all_slots:
                        from_time = datetime.strptime(slot['datetime'], '%Y-%m-%d %H:%M:%S')
                        from_time = timezone.localize(from_time)
                        slot_duration = float(slot['slot_duration'])
                        to_time = from_time + timedelta(hours=slot_duration)

                        availableslots.append({
                            'from': from_time.isoformat(),
                            'to': to_time.isoformat()
                        })

                    # Sort slots by datetime
                    availableslots.sort(key=lambda x: x['from'])

                    return request.make_json_response({
                        "availableslots": availableslots})
                else:
                    return "no slots is available"
            else:
                return "no service is available for this id"
        else:
            return "no service id or start date or end date is given"
